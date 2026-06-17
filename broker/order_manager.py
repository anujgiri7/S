"""
broker/order_manager.py
────────────────────────
Places and manages Nifty options orders via Zerodha Kite.
Supports:
  - Initial entry + SL + target placement
  - SL modification for trailing stop
  - Target cancellation when replacing with new target
  - Position monitoring (live premium fetch)
  - Square off all
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from kiteconnect import KiteConnect
from broker.kite_connector import get_kite
import logging

logger = logging.getLogger(__name__)


class OrderManager:

    def __init__(self):
        self.kite: KiteConnect = get_kite()

    # ── PLACE COMPLETE TRADE ─────────────────────────────────────────
    def place_options_trade(self, signal: dict) -> dict:
        direction   = signal["direction"]
        strike      = signal["strike"]
        option_type = signal["option_type"]
        expiry      = signal["expiry"]
        live_premium= round(signal["entry_price"], 1)
        qty         = signal["quantity"]

        tradingsymbol = self._build_symbol(strike, option_type, expiry)
        result = {
            "tradingsymbol":  tradingsymbol,
            "entry_order_id": None,
            "sl_order_id":    None,
            "target_order_id":None,
            "status":         "PENDING",
            "error":          None,
            "entry_premium":  live_premium,
            "initial_sl":     round(live_premium - 25, 1),
            "initial_target": round(live_premium + 50, 1),
        }

        txn_buy   = KiteConnect.TRANSACTION_TYPE_BUY
        txn_sell  = KiteConnect.TRANSACTION_TYPE_SELL
        entry_txn = txn_buy  if direction == "BUY" else txn_sell
        exit_txn  = txn_sell if direction == "BUY" else txn_buy

        # ── Step 1: Entry order (LIMIT +2% for immediate fill) ───────
        # Fetch current live price immediately before placing — signal price
        # may be up to 150s stale by the time execution reaches here.
        current_premium = self.get_live_premium(tradingsymbol)
        if current_premium > 0:
            logger.info(f"[ENTRY] Live LTP=₹{current_premium} "
                        f"(signal was ₹{live_premium}) | {tradingsymbol}")
            live_premium = current_premium
        else:
            logger.warning(f"[ENTRY] LTP fetch failed — using signal price ₹{live_premium}")
        limit_price = round(live_premium * 1.02, 1)
        try:
            entry_id = self.kite.place_order(
                variety=KiteConnect.VARIETY_REGULAR,
                exchange="NFO", tradingsymbol=tradingsymbol,
                transaction_type=entry_txn, quantity=qty,
                product=KiteConnect.PRODUCT_MIS,
                order_type=KiteConnect.ORDER_TYPE_LIMIT,
                price=limit_price,
                validity=KiteConnect.VALIDITY_DAY,
                tag="NIFTYBOT_ENTRY"
            )
            result["entry_order_id"] = entry_id
            logger.info(f"[ENTRY] Placed | ID={entry_id} | {tradingsymbol} | "
                        f"ltp=₹{live_premium} limit=₹{limit_price} (+2%)")
        except Exception as e:
            result["status"] = "FAILED"
            result["error"]  = str(e)
            logger.error(f"[ENTRY] Failed to place: {e}")
            return result

        # ── Step 2: Wait for entry to fill (poll every 2s, max 60s) ──
        fill_price    = None
        entry_status  = "UNKNOWN"
        for attempt in range(30):          # 30 × 2s = 60 seconds max
            time.sleep(2)
            entry_status = self.get_order_status(entry_id)
            logger.info(f"[ENTRY] Poll {attempt+1}/30 | ID={entry_id} | status={entry_status}")
            if entry_status == "COMPLETE":
                fill_price = self._get_fill_price(entry_id) or live_premium
                logger.info(f"[ENTRY] Filled | ID={entry_id} | fill=₹{fill_price}")
                break
            if entry_status in ("REJECTED", "CANCELLED"):
                logger.error(f"[ENTRY] {entry_status} | ID={entry_id}")
                result["status"] = "FAILED"
                result["error"]  = f"Entry order {entry_status}"
                return result

        if entry_status != "COMPLETE":
            logger.error(f"[ENTRY] Not filled after 60s (status={entry_status}) — cancelling")
            try:
                self.kite.cancel_order(variety=KiteConnect.VARIETY_REGULAR,
                                       order_id=entry_id)
                logger.info(f"[ENTRY] Cancelled unfilled order {entry_id}")
            except Exception as ce:
                logger.error(f"[ENTRY] Cancel failed {entry_id}: {ce}")
            result["status"] = "FAILED"
            result["error"]  = f"Entry not filled after 60s (status={entry_status})"
            return result

        result["entry_premium"] = fill_price

        # ── Step 3: Confirm position is registered before placing SL ──
        # A SELL order on an unregistered position is treated by Zerodha
        # as naked option writing and requires large additional margin.
        # Poll kite.positions() until the long position appears.
        time.sleep(2)
        pos_qty = self._confirm_position(tradingsymbol)
        if pos_qty <= 0:
            logger.warning(f"[POSITION] Not visible yet for {tradingsymbol} — retrying in 3s")
            time.sleep(3)
            pos_qty = self._confirm_position(tradingsymbol)
        if pos_qty <= 0:
            logger.error(f"[POSITION] Not confirmed after fill — emergency market exit")
            try:
                exit_id = self.kite.place_order(
                    variety=KiteConnect.VARIETY_REGULAR,
                    exchange="NFO", tradingsymbol=tradingsymbol,
                    transaction_type=exit_txn, quantity=qty,
                    product=KiteConnect.PRODUCT_MIS,
                    order_type=KiteConnect.ORDER_TYPE_MARKET,
                    validity=KiteConnect.VALIDITY_DAY,
                    tag="NIFTYBOT_EMERGENCY_EXIT"
                )
                logger.info(f"[POSITION] Emergency exit placed | ID={exit_id}")
            except Exception as ee:
                logger.error(f"[POSITION] Emergency exit failed: {ee} — MANUAL ACTION REQUIRED")
            result["status"] = "FAILED"
            result["error"]  = "Position not confirmed in Zerodha after entry fill"
            return result
        logger.info(f"[POSITION] Confirmed {tradingsymbol} qty={pos_qty} — safe to place SL")

        # ── Step 4: SL order based on actual fill price ───────────────
        sl_trigger = round(fill_price - 25, 1)
        sl_limit   = round(sl_trigger - 2, 1)
        result["initial_sl"] = sl_trigger
        try:
            sl_id = self.kite.place_order(
                variety=KiteConnect.VARIETY_REGULAR,
                exchange="NFO", tradingsymbol=tradingsymbol,
                transaction_type=exit_txn, quantity=qty,
                product=KiteConnect.PRODUCT_MIS,
                order_type=KiteConnect.ORDER_TYPE_SL,
                trigger_price=sl_trigger,
                price=sl_limit,
                validity=KiteConnect.VALIDITY_DAY,
                tag="NIFTYBOT_SL"
            )
            result["sl_order_id"] = sl_id
            logger.info(f"[SL] Placed | ID={sl_id} | trigger=₹{sl_trigger} limit=₹{sl_limit}")
        except Exception as e:
            # Entry is filled — must exit immediately at market to avoid unprotected position
            logger.error(f"[SL] Failed to place: {e} — emergency exit on {tradingsymbol}")
            try:
                exit_id = self.kite.place_order(
                    variety=KiteConnect.VARIETY_REGULAR,
                    exchange="NFO", tradingsymbol=tradingsymbol,
                    transaction_type=exit_txn, quantity=qty,
                    product=KiteConnect.PRODUCT_MIS,
                    order_type=KiteConnect.ORDER_TYPE_MARKET,
                    validity=KiteConnect.VALIDITY_DAY,
                    tag="NIFTYBOT_EMERGENCY_EXIT"
                )
                logger.info(f"[SL] Emergency market exit placed | ID={exit_id}")
            except Exception as ee:
                logger.error(f"[SL] Emergency exit also failed: {ee} — MANUAL ACTION REQUIRED")
            result["status"] = "FAILED"
            result["error"]  = f"SL failed — emergency exit placed: {e}"
            return result

        # ── Step 5: Target order based on actual fill price ───────────
        target_price = round(fill_price + 50, 1)
        result["initial_target"] = target_price
        try:
            tgt_id = self.kite.place_order(
                variety=KiteConnect.VARIETY_REGULAR,
                exchange="NFO", tradingsymbol=tradingsymbol,
                transaction_type=exit_txn, quantity=qty,
                product=KiteConnect.PRODUCT_MIS,
                order_type=KiteConnect.ORDER_TYPE_LIMIT,
                price=target_price,
                validity=KiteConnect.VALIDITY_DAY,
                tag="NIFTYBOT_TARGET"
            )
            result["target_order_id"] = tgt_id
            result["status"] = "OPEN"
            logger.info(f"[TARGET] Placed | ID={tgt_id} | price=₹{target_price}")
        except Exception as e:
            # SL is live — position is protected even without a target order
            logger.error(f"[TARGET] Failed (SL is active, position protected): {e}")
            result["status"] = "OPEN"
            result["error"]  = f"Target failed (SL active): {e}"

        logger.info(f"[TRADE] Complete | {tradingsymbol} | fill=₹{fill_price} | "
                    f"SL=₹{sl_trigger} | target=₹{target_price} | status={result['status']}")
        return result

    # ── MODIFY SL ORDER (for trailing) ───────────────────────────────
    def modify_sl_order(self, sl_order_id: str,
                         new_trigger: float) -> bool:
        """
        Update the SL trigger price for trailing stop loss.
        Called when premium hits target and we trail the SL up.
        """
        try:
            new_trigger = round(new_trigger, 1)
            new_limit   = round(new_trigger - 1.0, 1)
            self.kite.modify_order(
                variety=KiteConnect.VARIETY_REGULAR,
                order_id=sl_order_id,
                trigger_price=new_trigger,
                price=new_limit,
            )
            logger.info(f"SL modified: {sl_order_id} → trigger {new_trigger} limit {new_limit}")
            return True
        except Exception as e:
            logger.error(f"SL modify failed {sl_order_id}: {e}")
            return False

    # ── CANCEL ORDER ─────────────────────────────────────────────────
    def cancel_order(self, order_id: str) -> bool:
        try:
            self.kite.cancel_order(
                variety=KiteConnect.VARIETY_REGULAR,
                order_id=order_id
            )
            logger.info(f"Order cancelled: {order_id}")
            return True
        except Exception as e:
            logger.error(f"Cancel failed {order_id}: {e}")
            return False

    # ── GET LIVE PREMIUM ─────────────────────────────────────────────
    def get_live_premium(self, tradingsymbol: str) -> float:
        """
        Fetch current live LTP of an options contract.
        Used by position monitor for trailing SL decisions.
        """
        try:
            quote = self.kite.ltp(f"NFO:{tradingsymbol}")
            ltp   = quote.get(f"NFO:{tradingsymbol}", {}).get("last_price", 0)
            return float(ltp)
        except Exception as e:
            logger.warning(f"LTP fetch failed {tradingsymbol}: {e}")
            return 0.0

    # ── MARKET SQUARE OFF ────────────────────────────────────────────
    def square_off_position(self, tradingsymbol: str,
                             qty: int, direction: str) -> bool:
        """Square off a specific position at market price."""
        try:
            exit_txn = KiteConnect.TRANSACTION_TYPE_SELL \
                       if direction == "BUY" else KiteConnect.TRANSACTION_TYPE_BUY
            self.kite.place_order(
                variety=KiteConnect.VARIETY_REGULAR,
                exchange="NFO", tradingsymbol=tradingsymbol,
                transaction_type=exit_txn, quantity=qty,
                product=KiteConnect.PRODUCT_MIS,
                order_type=KiteConnect.ORDER_TYPE_MARKET,
                validity=KiteConnect.VALIDITY_DAY,
                tag="NIFTYBOT_SQUAREOFF"
            )
            logger.info(f"Squared off: {tradingsymbol}")
            return True
        except Exception as e:
            logger.error(f"Square off failed {tradingsymbol}: {e}")
            return False

    # ── GET ORDER STATUS ─────────────────────────────────────────────
    def get_order_status(self, order_id: str) -> str:
        try:
            history = self.kite.order_history(order_id)
            if history:
                return history[-1].get("status", "UNKNOWN")
        except Exception as e:
            logger.error(f"Status check failed {order_id}: {e}")
        return "UNKNOWN"

    # ── GET ALL POSITIONS ─────────────────────────────────────────────
    def get_positions(self) -> list:
        try:
            return self.kite.positions().get("day", [])
        except Exception as e:
            logger.error(f"Positions fetch failed: {e}")
            return []

    # ── SQUARE OFF ALL ───────────────────────────────────────────────
    def square_off_all(self):
        """3:15 PM emergency square off."""
        positions = self.get_positions()
        for pos in positions:
            if pos["quantity"] != 0 and "NIFTY" in pos.get("tradingsymbol", ""):
                try:
                    txn = KiteConnect.TRANSACTION_TYPE_SELL \
                          if pos["quantity"] > 0 else KiteConnect.TRANSACTION_TYPE_BUY
                    self.kite.place_order(
                        variety=KiteConnect.VARIETY_REGULAR,
                        exchange="NFO",
                        tradingsymbol=pos["tradingsymbol"],
                        transaction_type=txn,
                        quantity=abs(pos["quantity"]),
                        product=KiteConnect.PRODUCT_MIS,
                        order_type=KiteConnect.ORDER_TYPE_MARKET,
                        validity=KiteConnect.VALIDITY_DAY,
                        tag="NIFTYBOT_SQUAREOFF"
                    )
                    logger.info(f"Squared off: {pos['tradingsymbol']}")
                except Exception as e:
                    logger.error(f"Square off failed {pos['tradingsymbol']}: {e}")

    # ── CONFIRM POSITION EXISTS ──────────────────────────────────────
    def _confirm_position(self, tradingsymbol: str) -> int:
        """
        Check kite.positions() for a non-zero net quantity on tradingsymbol.
        Returns net quantity held (> 0 means long position confirmed), else 0.
        """
        try:
            positions = self.kite.positions().get("day", [])
            for p in positions:
                if p.get("tradingsymbol") == tradingsymbol:
                    net_qty = int(p.get("quantity", 0))
                    if net_qty > 0:
                        return net_qty
        except Exception as e:
            logger.warning(f"[POSITION] Confirm check failed for {tradingsymbol}: {e}")
        return 0

    # ── GET ACTUAL FILL PRICE ────────────────────────────────────────
    def _get_fill_price(self, order_id: str) -> float:
        try:
            history = self.kite.order_history(order_id)
            if history:
                return float(history[-1].get("average_price", 0) or 0)
        except Exception as e:
            logger.warning(f"Could not fetch fill price for {order_id}: {e}")
        return 0.0

    # ── BUILD TRADING SYMBOL ─────────────────────────────────────────
    def _build_symbol(self, strike: int, option_type: str,
                       expiry: str) -> str:
        from datetime import datetime
        try:
            dt  = datetime.strptime(expiry, "%d-%b-%Y")
            yy  = dt.strftime("%y")
            mm  = str(dt.month)
            dd  = dt.strftime("%d")
            return f"NIFTY{yy}{mm}{dd}{strike}{option_type}"
        except Exception:
            return f"NIFTY{expiry}{strike}{option_type}"