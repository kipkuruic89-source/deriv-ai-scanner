 
import streamlit as st
import streamlit.components.v1 as components
import websocket
import json
import time
import pandas as pd
import math

from decimal import Decimal
from streamlit_autorefresh import st_autorefresh

# =========================================
# PAGE CONFIGURATION
# =========================================

st.set_page_config(
    page_title="Deriv AI Signal Scanner",
    page_icon="🤖",
    layout="wide"
)

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

MARKETS = {
    "Volatility 10": "R_10",
    "Volatility 25": "R_25",
    "Volatility 50": "R_50",
    "Volatility 75": "R_75",
    "Volatility 100": "R_100",
    "Volatility 10 (1s)": "1HZ10V",
    "Volatility 25 (1s)": "1HZ25V",
    "Volatility 50 (1s)": "1HZ50V",
    "Volatility 75 (1s)": "1HZ75V",
    "Volatility 100 (1s)": "1HZ100V",
}

MIN_HISTORY = 500
MIN_SCORE = 90


# =========================================
# SESSION STATE
# =========================================

defaults = {
    "scanning": False,
    "run_once": False,
    "signal": None,
    "last_error": None,
    "sound_key": None,
    "last_scan": None,
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


# =========================================
# DIGIT FUNCTIONS
# =========================================

def get_digit(price, precision):

    value = Decimal(str(price))
    scaled = value * (Decimal(10) ** int(precision))

    return int(abs(scaled)) % 10


def calculate_volatility(prices):

    values = [float(x) for x in prices]

    if len(values) < 3:
        return 0

    changes = []

    for i in range(1, len(values)):

        previous = abs(values[i - 1])

        if previous == 0:
            continue

        change = abs(values[i] - values[i - 1]) / previous * 100
        changes.append(change)

    if not changes:
        return 0

    return round(
        math.sqrt(sum(x * x for x in changes) / len(changes)),
        6
    )


def convert_history(history):

    prices = history.get("prices", [])
    times = history.get("times", [])

    if not prices:
        return None

    precision = max(
        len(str(price).split(".")[1])
        if "." in str(price) else 0
        for price in prices
    )

    digits = [
        get_digit(price, precision)
        for price in prices
    ]

    return {
        "prices": prices,
        "digits": digits,
        "times": times,
        "last_epoch": max(times) if times else 0,
        "volatility": calculate_volatility(prices),
        "latest_digit": digits[-1],
        "latest_price": prices[-1],
    }


# =========================================
# FETCH ALL MARKETS
# =========================================

def fetch_all_markets():

    ws = websocket.create_connection(
        WS_URL,
        timeout=3
    )

    histories = {}
    errors = {}

    try:

        for index, (name, symbol) in enumerate(MARKETS.items()):

            ws.send(json.dumps({
                "ticks_history": symbol,
                "count": MIN_HISTORY,
                "end": "latest",
                "style": "ticks",
                "req_id": 100 + index
            }))

        expected = len(MARKETS)
        deadline = time.time() + 25

        while len(histories) + len(errors) < expected:

            if time.time() > deadline:
                break

            try:
                response = json.loads(ws.recv())
            except websocket.WebSocketTimeoutException:
                continue

            req_id = response.get("req_id")

            if req_id is None:
                continue

            index = req_id - 100

            if not 0 <= index < len(MARKETS):
                continue

            name = list(MARKETS.keys())[index]

            if response.get("error"):

                errors[name] = response["error"].get(
                    "message", "Market error"
                )
                continue

            if response.get("msg_type") == "history":

                result = convert_history(
                    response.get("history", {})
                )

                if result and len(result["digits"]) >= 100:
                    histories[name] = result
                else:
                    errors[name] = "Insufficient history."

        return histories, errors

    finally:
        ws.close()


# =========================================
# CONTRACT SCORING
# =========================================

def calculate_score(digits, contract, barrier=None):

    if not digits:
        return 0

    if contract == "OVER":
        count = sum(d > barrier for d in digits)

    elif contract == "UNDER":
        count = sum(d < barrier for d in digits)

    elif contract == "MATCHES":
        count = sum(d == barrier for d in digits)

    elif contract == "DIFFERS":
        count = sum(d != barrier for d in digits)

    elif contract == "EVEN":
        count = sum(d % 2 == 0 for d in digits)

    elif contract == "ODD":
        count = sum(d % 2 == 1 for d in digits)

    else:
        return 0

    return round(count / len(digits) * 100, 2)


# =========================================
# FIND SIGNALS
# =========================================

def find_signals(histories, family):

    candidates = []

    for market, data in histories.items():

        digits = data["digits"]

        if len(digits) < 100:
            continue

        contracts = []

        if family in ["All Three", "Over / Under"]:

            for barrier in range(0, 9):
                contracts.append(("OVER", barrier))

            for barrier in range(1, 10):
                contracts.append(("UNDER", barrier))

        if family in ["All Three", "Matches / Differs"]:

            for barrier in range(10):
                contracts.append(("MATCHES", barrier))
                contracts.append(("DIFFERS", barrier))

        if family in ["All Three", "Even / Odd"]:

            contracts.append(("EVEN", None))
            contracts.append(("ODD", None))

        for contract, barrier in contracts:

            score = calculate_score(
                digits,
                contract,
                barrier
            )

            candidates.append({
                "market": market,
                "symbol": MARKETS[market],
                "contract": contract,
                "barrier": barrier,
                "score": score,
                "data": data,
                "sample": len(digits),
            })

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    qualified = [
        item for item in candidates
        if item["score"] > MIN_SCORE
    ]

    return qualified, candidates


# =========================================
# SOUND ALERT
# =========================================

def play_entry_sound():

    components.html(
        """
        <script>
        try {
            const audio = new AudioContext();
            const oscillator = audio.createOscillator();
            const volume = audio.createGain();

            oscillator.connect(volume);
            volume.connect(audio.destination);

            oscillator.frequency.value = 880;
            volume.gain.value = 0.2;

            oscillator.start();

            setTimeout(() => {
                oscillator.stop();
                audio.close();
            }, 1000);
        } catch(error) {
            console.log(error);
        }
        </script>
        """,
        height=0
    )


# =========================================
# DASHBOARD
# =========================================

st.title("🤖 DERIV AI SIGNAL SCANNER")

st.write(
    "Multi-market Synthetic Indices analysis "
    "and digit signal detection."
)

st.caption(
    "The scanner analyses historical digit frequencies. "
    "A high historical percentage is not a guaranteed "
    "probability of winning."
)

st.divider()


# =========================================
# USER CHOICE
# =========================================

st.subheader("Choose Your Entry Family")

family = st.selectbox(
    "Which type of contract should the AI analyse?",
    [
        "All Three",
        "Over / Under",
        "Matches / Differs",
        "Even / Odd"
    ]
)

st.caption(
    "All Three allows the scanner to compare all six "
    "contract directions."
)


# =========================================
# CONTROL BUTTONS
# =========================================

st.subheader("AI Analysis Controls")

c1, c2, c3 = st.columns(3)

with c1:

    if st.button(
        "▶ START ANALYSIS",
        type="primary",
        use_container_width=True
    ):

        st.session_state.scanning = True
        st.session_state.run_once = False
        st.session_state.signal = None
        st.session_state.last_error = None
        st.session_state.sound_key = None

with c2:

    if st.button(
        "🎯 PREDICT SIGNAL",
        use_container_width=True
    ):

        st.session_state.scanning = False
        st.session_state.run_once = True
        st.session_state.signal = None
        st.session_state.last_error = None
        st.session_state.sound_key = None

with c3:

    if st.button(
        "⏹ STOP ANALYSIS",
        use_container_width=True
    ):

        st.session_state.scanning = False
        st.session_state.run_once = False


# =========================================
# STATUS
# =========================================

if st.session_state.scanning:

    st.success("AI ANALYSIS RUNNING")

    st_autorefresh(
        interval=5000,
        key="analysis_refresh"
    )

else:

    st.warning("AI ANALYSIS STOPPED")


# =========================================
# ANALYSIS ENGINE
# =========================================

should_scan = (
    st.session_state.scanning
    or st.session_state.run_once
)

if should_scan:

    try:

        with st.spinner(
            "Analysing all available Synthetic Indices..."
        ):

            histories, errors = fetch_all_markets()

        st.session_state.last_scan = time.strftime(
            "%H:%M:%S"
        )

        if not histories:

            st.error(
                "No market history received. "
                "Check your connection."
            )

        else:

            qualified, ranked = find_signals(
                histories,
                family
            )

            st.session_state.run_once = False

            if qualified:

                best = qualified[0]

                st.session_state.signal = best

                # Automatically stop after finding a signal.
                st.session_state.scanning = False

                signal_key = (
                    best["symbol"],
                    best["contract"],
                    best["barrier"]
                )

                if st.session_state.sound_key != str(signal_key):

                    play_entry_sound()

                    st.session_state.sound_key = str(signal_key)

            elif not st.session_state.scanning:

                st.session_state.signal = None

            # =================================
            # MARKET RANKING
            # =================================

            st.divider()

            st.subheader("📊 Market Analysis Results")

            rows = []

            for item in ranked[:15]:

                rows.append({
                    "Market": item["market"],
                    "Contract": item["contract"],
                    "Digit / Barrier": (
                        item["barrier"]
                        if item["barrier"] is not None
                        else "No barrier"
                    ),
                    "Historical frequency": (
                        str(item["score"]) + "%"
                    ),
                    "Sample size": item["sample"],
                    "Volatility measure": (
                        str(item["data"]["volatility"]) + "%"
                    )
                })

            if rows:

                st.dataframe(
                    pd.DataFrame(rows),
                    use_container_width=True,
                    hide_index=True
                )

            if errors:

                with st.expander("Markets with errors"):

                    for name, error in errors.items():
                        st.write(f"{name}: {error}")

            # =================================
            # NO SIGNAL
            # =================================

            if not qualified:

                st.warning(
                    "NO QUALIFYING SIGNAL FOUND. "
                    "No candidate exceeded 90%. "
                    "The scanner will continue if Start Analysis "
                    "is still running."
                )

    except Exception as error:

        st.session_state.run_once = False
        st.session_state.last_error = str(error)

        st.error("Analysis error: " + str(error))


# =========================================
# SIGNAL DISPLAY
# =========================================

st.divider()

st.subheader("🎯 PREDICTED ENTRY SIGNAL")

signal = st.session_state.signal

if signal:

    st.success("QUALIFYING SIGNAL FOUND — ANALYSIS STOPPED")

    a, b, c = st.columns(3)

    a.metric("MARKET TO ENTER", signal["market"])

    b.metric("CONTRACT", signal["contract"])

    c.metric("HISTORICAL SCORE", f'{signal["score"]}%')

    st.divider()

    st.markdown("### Entry Information")

    st.write("**Synthetic Index:**", signal["market"])

    st.write("**Market symbol:**", signal["symbol"])

    st.write("**Entry direction:**", signal["contract"])

    if signal["barrier"] is not None:

        st.markdown(
            f"### Target digit: {signal['barrier']}"
        )

    else:

        st.markdown(
            f"### Digit type: {signal['contract']}"
        )

    st.write(
        "**Latest market digit:**",
        signal["data"]["latest_digit"]
    )

    st.write(
        "**Latest market price:**",
        signal["data"]["latest_price"]
    )

    st.write(
        "**Measured volatility:**",
        f'{signal["data"]["volatility"]}%'
    )

    st.write(
        "**Historical sample:**",
        signal["sample"],
        "ticks"
    )

    st.warning(
        "This is a historical-frequency signal, not a "
        "verified forecast. Check the live quote and contract "
        "conditions before entering any trade."
    )

else:

    st.info(
        "No entry signal displayed yet. "
        "Start Analysis or press Predict Signal."
    )


# =========================================
# FOOTER
# =========================================

st.divider()

st.caption(
    "DERIV AI SIGNAL SCANNER | Market analysis only | "
    "No automatic trading"
)

