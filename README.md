# TradingView → Alpaca Webhook Server

A production-ready Flask webhook server that receives **TradingView Pine Script alerts** and automatically places bracket orders on **Alpaca** using the **Ready/Set/Go** entry strategy.

## Strategy Overview

The Ready/Set/Go (RSG) strategy is a momentum entry system built around three price levels:

```
READY  — The trigger price (e.g. prior day high, key level) defined in Pine Script
SET    — Price retraces back to the READY level (retest)
GO     — A stop-limit order fires at the READY price when price revisits it
```

The entry is anchored to the **READY price**, not the bar close — ensuring the retest is the actual entry point, not a chasing fill.

## Order Logic

For every valid alert received:

```
Entry:       Stop-Limit at READY price (stop activates at trigger, limit = trigger + 2% slippage cap)
Take Profit: 1.5R above GO bar close (minimum 3% enforced)
Stop Loss:   Pine Script SL level − 0.5% buffer
Position:    $5,000 fixed investment, sized by GO bar close price
```

Risk/reward is calculated from the GO bar close. If the 1.5R target is below the 3% minimum, the minimum takes precedence.

## Architecture

```
TradingView Pine Script
        │  alert() fires on candle close
        ▼
  Webhook URL (ngrok tunnel)
        │  POST /webhook/ready-set-go/<token>
        ▼
  Flask Server (this repo)
        │  validates token → checks market hours → checks max positions
        ▼
  Alpaca Paper/Live API
        │  stop-limit bracket order with TP + SL
        ▼
  Background thread monitors fill → OCO exits attach automatically
```

## Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/webhook/ready-set-go/<token>` | Receive TradingView alert and place bracket order |
| `GET` | `/health` | Server status, market hours, open positions |
| `GET` | `/positions` | Current open positions with P&L |
| `GET` | `/pending` | Symbols currently being processed |

## Setup

### Prerequisites
- Python 3.11+
- Alpaca account (paper or live): [alpaca.markets](https://alpaca.markets)
- TradingView Pro+ (for webhook alerts)
- [ngrok](https://ngrok.com) for tunnel (free tier works)

### Installation

```bash
git clone https://github.com/nimitzanalytica/tradingview-alpaca-webhook.git
cd tradingview-alpaca-webhook

python -m venv venv
venv\Scripts\activate        # Windows
source venv/bin/activate     # Mac/Linux

pip install -r requirements.txt

cp .env.example .env
# Edit .env with your credentials
```

### Run

```bash
# Terminal 1 — start the Flask server
python webhook_server_rsg.py

# Terminal 2 — expose it to the internet
ngrok http 5000
```

Copy the ngrok HTTPS URL into your TradingView alert webhook field.

## TradingView Alert Configuration

**Webhook URL:**
```
https://YOUR_NGROK_URL/webhook/ready-set-go/YOUR_WEBHOOK_SECRET
```

**Alert message (JSON):**
```json
{
  "action":    "buy",
  "symbol":    "{{ticker}}",
  "price":     {{close}},
  "trigger":   <your_ready_price>,
  "stop_loss": <your_sl_level>,
  "timeframe": "{{interval}}"
}
```

Set the alert to fire on **candle close** (`alert.freq_once_per_bar_close` in Pine Script).

## Environment Variables

```dotenv
ALPACA_API_KEY_D=your_alpaca_api_key
ALPACA_SECRET_KEY_D=your_alpaca_secret_key
WEBHOOK_SECRET=your_secret_token
```

**Switch to live trading:** Change `ALPACA_BASE_URL` in the script from `paper-api.alpaca.markets` to `api.alpaca.markets`.

## Configuration

All strategy parameters are at the top of `webhook_server_rsg.py`:

| Parameter | Default | Description |
|---|---|---|
| `RSG_INVESTMENT_AMOUNT` | `5000` | Fixed dollar amount per trade |
| `RSG_MIN_PROFIT_PCT` | `3.0` | Minimum take profit % |
| `RSG_RISK_REWARD_RATIO` | `1.5` | Target R:R ratio |
| `RSG_SL_BUFFER_PCT` | `0.5` | Buffer below Pine Script SL level |
| `RSG_SLIPPAGE_CAP_PCT` | `2.0` | Max fill slippage above trigger |
| `MAX_POSITIONS` | `999` | Maximum concurrent open positions |

## Safety Features

- **Token authentication** — every webhook request requires a secret token in the URL
- **Market hours check** — alerts outside market hours are ignored
- **Duplicate prevention** — `rsg_pending_symbols` set prevents double-processing the same symbol
- **Max positions guard** — won't place new orders if position limit is reached
- **Invalid trade check** — skips if stop loss ≥ trigger price

## Requirements

```
flask
alpaca-trade-api
pytz
python-dotenv
```

## Disclaimer

This software is for educational purposes. Algorithmic trading involves significant financial risk. Past performance does not guarantee future results. Always test thoroughly on paper trading before using real capital.

## License

MIT
