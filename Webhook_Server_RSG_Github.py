from flask import Flask, request, jsonify
import alpaca_trade_api as tradeapi
from datetime import datetime
import threading
import time
import pytz
import os
from dotenv import load_dotenv
load_dotenv()

app = Flask(__name__)

# ===== CONFIGURATION =====
ALPACA_BASE_URL  = "https://paper-api.alpaca.markets"
WEBHOOK_SECRET   = os.getenv("WEBHOOK_SECRET")
MAX_POSITIONS    = 999

ALPACA_API_KEY_D    = os.getenv("ALPACA_API_KEY_D")
ALPACA_SECRET_KEY_D = os.getenv("ALPACA_SECRET_KEY_D")
api_d = tradeapi.REST(ALPACA_API_KEY_D, ALPACA_SECRET_KEY_D, ALPACA_BASE_URL, api_version='v2')

# ===== READY SET GO CONFIGURATION =====
RSG_INVESTMENT_AMOUNT = 5000
RSG_MIN_PROFIT_PCT    = 3.0
RSG_RISK_REWARD_RATIO = 1.5
RSG_SL_BUFFER_PCT     = 0.5
RSG_SLIPPAGE_CAP_PCT  = 2.0

rsg_pending_symbols = set()


# ═══════════════════════════════════════════════════════
#  READY SET GO — HELPERS
# ═══════════════════════════════════════════════════════

def rsg_place_bracket_order(symbol, entry_price, trigger_price, stop_loss_price, investment_amount):
    """
    entry_price    — GO bar close (used for qty / order value only)
    trigger_price  — READY price (used as the stop-limit entry anchor)
    stop_loss_price — Pine Script SL level (swing low or body low fallback)
    """
    try:
        qty = int(investment_amount / entry_price)
        if qty <= 0:
            return {"error": "Investment amount too small for this price"}

        # Entry is anchored to the READY (trigger) price, not the GO bar close.
        # The stop activates at the READY level; limit allows up to 1% slippage
        # above it so a retest fill is virtually guaranteed.
        entry_stop  = round(trigger_price, 2)
        entry_limit = round(trigger_price * (1 + RSG_SLIPPAGE_CAP_PCT / 100), 2)
        sl_price    = round(stop_loss_price * (1 - RSG_SL_BUFFER_PCT / 100), 2)

        risk       = entry_price - sl_price
        rr_tp      = round(entry_price + (risk * RSG_RISK_REWARD_RATIO), 2)
        min_pct_tp = round(entry_price * (1 + RSG_MIN_PROFIT_PCT / 100), 2)

        if rr_tp >= min_pct_tp:
            take_profit_price = rr_tp
            actual_rr         = RSG_RISK_REWARD_RATIO
            method            = f"{RSG_RISK_REWARD_RATIO}R"
        else:
            take_profit_price = min_pct_tp
            actual_rr         = round((min_pct_tp - entry_stop) / risk, 2) if risk > 0 else 0
            method            = f"{RSG_MIN_PROFIT_PCT}% minimum"

        risk_per_share   = entry_price - sl_price
        reward_per_share = take_profit_price - entry_price
        risk_pct         = round((risk_per_share   / entry_price) * 100, 2)
        reward_pct       = round((reward_per_share / entry_price) * 100, 2)

        print(f"\n📐 [READY SET GO] TRADE SETUP: {symbol}")
        print(f"   GO Bar Close: ${round(entry_price, 2)}  (TP/SL reference + qty sizing)")
        print(f"   Entry Stop:   ${entry_stop}  (READY price — retest entry)")
        print(f"   Entry Limit:  ${entry_limit}  (max fill, {RSG_SLIPPAGE_CAP_PCT}% slippage cap)")
        print(f"   Stop Loss:    ${sl_price}     ({risk_pct}% risk, {RSG_SL_BUFFER_PCT}% below Pine Script level ${round(stop_loss_price, 2)})")
        print(f"   Take Profit:  ${take_profit_price}   ({reward_pct}% reward | {actual_rr}R | method: {method})")
        print(f"   Qty:          {qty} shares")
        print(f"   Risk $:       ${round(risk_per_share   * qty, 2)}")
        print(f"   Reward $:     ${round(reward_per_share * qty, 2)}")

        order = api_d.submit_order(
            symbol=symbol,
            qty=qty,
            side='buy',
            type='stop_limit',
            time_in_force='gtc',
            stop_price=str(entry_stop),
            limit_price=str(entry_limit),
            order_class='bracket',
            take_profit={'limit_price': str(take_profit_price)},
            stop_loss={'stop_price': str(sl_price)}
        )

        print(f"\n✅ [READY SET GO] BRACKET ORDER PLACED — Order ID: {order.id}")

        return {
            "success":        True,
            "order_id":       order.id,
            "symbol":         symbol,
            "qty":            qty,
            "entry_stop":     entry_stop,
            "entry_limit":    entry_limit,
            "stop_loss":      sl_price,
            "take_profit":    take_profit_price,
            "risk_pct":       risk_pct,
            "reward_pct":     reward_pct,
            "actual_rr":      actual_rr,
            "tp_method":      method,
            "risk_dollars":   round(risk_per_share   * qty, 2),
            "reward_dollars": round(reward_per_share * qty, 2)
        }

    except Exception as e:
        print(f"❌ [READY SET GO] ERROR placing order: {e}")
        return {"error": str(e)}


def rsg_process_signal(symbol, entry_price, trigger_price, stop_loss_price):
    try:
        time.sleep(2)

        sl_price = round(stop_loss_price * (1 - RSG_SL_BUFFER_PCT / 100), 2)
        if sl_price >= trigger_price:
            print(f"⚠️ [READY SET GO] Stop loss ${sl_price} >= trigger ${trigger_price} — skipping {symbol}")
            return

        positions = api_d.list_positions()
        if len(positions) >= MAX_POSITIONS:
            print(f"⚠️ [READY SET GO] Max positions reached — skipping {symbol}")
            return

        result = rsg_place_bracket_order(symbol, entry_price, trigger_price, stop_loss_price, RSG_INVESTMENT_AMOUNT)

        if result.get('success'):
            print(f"\n✅ [READY SET GO] SUCCESS: {symbol}")
            print(f"   Entry (READY): ${result['entry_stop']} | SL: ${result['stop_loss']} | TP: ${result['take_profit']} ({result['tp_method']})")
        else:
            print(f"❌ [READY SET GO] FAILED: {symbol} — {result.get('error')}")

    except Exception as e:
        print(f"❌ [READY SET GO] Error processing signal for {symbol}: {e}")
    finally:
        rsg_pending_symbols.discard(symbol)


# ═══════════════════════════════════════════════════════
#  WEBHOOK ENDPOINT
# ═══════════════════════════════════════════════════════

@app.route('/webhook/ready-set-go/<token>', methods=['POST'])
def webhook_ready_set_go(token):
    if token != WEBHOOK_SECRET:
        return jsonify({"error": "Unauthorized"}), 401

    try:
        data = request.get_json(force=True, silent=True)
        if data is None:
            return jsonify({"error": "Invalid JSON", "raw": request.data.decode('utf-8')}), 400
    except Exception:
        return jsonify({"error": "Invalid JSON"}), 400

    action        = data.get('action', '').lower()
    symbol        = data.get('symbol', '').upper()
    price         = float(data.get('price', 0))        # GO bar close
    trigger_price = float(data.get('trigger', 0))      # READY price from Pine Script
    stop_loss     = float(data.get('stop_loss', 0))
    timeframe     = data.get('timeframe', 'unknown')

    eastern = pytz.timezone("America/New_York")
    print(f"\n{'='*60}")
    print(f"📡 ALERT RECEIVED — Ready Set Go")
    print(f"   Symbol:        {symbol}")
    print(f"   Action:        {action}")
    print(f"   GO Bar Close:  ${price}")
    print(f"   READY Price:   ${trigger_price}  (stop-limit entry anchor)")
    print(f"   Stop Loss:     ${stop_loss}  (Pine Script SL level)")
    print(f"   Timeframe:     {timeframe}")
    print(f"   Time:          {datetime.now(eastern).strftime('%Y-%m-%d %I:%M:%S %p')} ET")
    print(f"{'='*60}")

    if not symbol or not action or price <= 0:
        return jsonify({"error": "Missing required fields"}), 400
    if trigger_price <= 0:
        return jsonify({"error": "Missing or invalid trigger price"}), 400
    if stop_loss <= 0:
        return jsonify({"error": "Missing or invalid stop_loss"}), 400

    clock = api_d.get_clock()
    if not clock.is_open:
        print("⚠️ Market is closed — ignoring alert")
        return jsonify({"message": "Market closed"}), 200

    if action != 'buy':
        return jsonify({"message": f"Action '{action}' ignored"}), 200

    positions = api_d.list_positions()
    if len(positions) >= MAX_POSITIONS:
        return jsonify({"message": "Max positions reached, skipping"}), 200

    if symbol in rsg_pending_symbols:
        return jsonify({"message": f"Already pending for {symbol}"}), 200

    rsg_pending_symbols.add(symbol)
    threading.Thread(
        target=rsg_process_signal,
        args=(symbol, price, trigger_price, stop_loss),
        daemon=True
    ).start()

    return jsonify({
        "message":       f"Ready Set Go signal received for {symbol}. Processing entry.",
        "symbol":        symbol,
        "go_bar_close":  price,
        "trigger_price": trigger_price,
        "stop_loss":     stop_loss,
        "account":       "D",
        "status":        "processing"
    }), 200


# ═══════════════════════════════════════════════════════
#  UTILITY ENDPOINTS
# ═══════════════════════════════════════════════════════

@app.route('/health', methods=['GET'])
def health():
    # Public: reports server status only, no account data
    clock = api_d.get_clock()
    return jsonify({
        "status":              "ok",
        "timestamp":           datetime.now().isoformat(),
        "market_open":         clock.is_open
    })


@app.route('/positions/<token>', methods=['GET'])
def positions(token):
    if token != WEBHOOK_SECRET:
        return jsonify({"error": "Unauthorized"}), 401
    try:
        def fmt(p):
            return {
                "symbol":          p.symbol,
                "qty":             p.qty,
                "avg_entry":       p.avg_entry_price,
                "current":         p.current_price,
                "unrealized_pl":   p.unrealized_pl,
                "unrealized_plpc": f"{float(p.unrealized_plpc)*100:.2f}%"
            }

        pos_d = [fmt(p) for p in api_d.list_positions()]
        return jsonify({
            "account_d": {"strategy": "Ready Set Go", "count": len(pos_d), "positions": pos_d}
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/pending/<token>', methods=['GET'])
def pending(token):
    if token != WEBHOOK_SECRET:
        return jsonify({"error": "Unauthorized"}), 401
    return jsonify({
        "ready_set_go_d": list(rsg_pending_symbols)
    })


# ═══════════════════════════════════════════════════════
#  STARTUP
# ═══════════════════════════════════════════════════════

if __name__ == '__main__':
    print("=" * 60)
    print("🚀 Ready Set Go Webhook Server")
    print("=" * 60)
    print()
    print("  ── 🟢 Ready Set Go (Account D) ──")
    print(f"    Investment per trade:  ${RSG_INVESTMENT_AMOUNT}")
    print(f"    Risk/Reward target:    {RSG_RISK_REWARD_RATIO}R")
    print(f"    Minimum profit target: {RSG_MIN_PROFIT_PCT}%")
    print(f"    SL buffer:             {RSG_SL_BUFFER_PCT}% below Pine Script level")
    print(f"    Slippage cap:          {RSG_SLIPPAGE_CAP_PCT}%")
    print(f"    Entry logic:           Stop-limit at READY price (retest)")
    print(f"    Max open positions:    {MAX_POSITIONS}")
    print()
    print("  ── Webhook URL ──")
    print(f"    https://YOUR_DOMAIN/webhook/ready-set-go/YOUR_SECRET")
    print()
    print("  ── .env keys required ──")
    print("    ALPACA_API_KEY_D")
    print("    ALPACA_SECRET_KEY_D")
    print("    WEBHOOK_SECRET")
    print()
    print("  Run ngrok:  ngrok http 5000")
    print("=" * 60)
    app.run(host='0.0.0.0', port=5000, debug=False)

# TradingView Alert Configuration:
# Webhook URL:   https://YOUR_DOMAIN/webhook/ready-set-go/YOUR_SECRET
# Message body:  {{alert_message}}
# Condition:     "Ready Set Go — Entry"
#
# Required Pine Script alert message JSON format:
# {
#   "action":    "buy",
#   "symbol":    "{{ticker}}",
#   "price":     {{close}},
#   "trigger":   <trigger_price>,
#   "stop_loss": <sl_value>,
#   "timeframe": "{{interval}}"
# }