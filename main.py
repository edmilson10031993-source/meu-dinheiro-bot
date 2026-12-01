
import os
import re
import json
import requests
import yfinance as yf
import xml.etree.ElementTree as ET

from pathlib import Path
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

# ==========================================================
# CONFIGURACAO
# ==========================================================

TOKEN = os.environ["MONEY_TELEGRAM_TOKEN"]

CHAT_IDS = [
    x.strip()
    for x in os.environ["MONEY_TELEGRAM_CHAT_IDS"].split(",")
    if x.strip()
]

TZ = ZoneInfo("America/Recife")
STATE_FILE = Path("state.json")
NEWS_HOURS = 24

WATCHLIST = [
    "KO", "PEP", "PG", "JNJ", "WMT",
    "MCD", "HD", "LOW", "CAT", "XOM",
    "CVX", "UPS"
]

DISCOUNT_RATE = 0.10
GROWTH_RATE = 0.03
TERMINAL_GROWTH = 0.025
MIN_MARGIN_OF_SAFETY = 0.20

HEADERS = {
    "User-Agent": "Mozilla/5.0 MeuDinheiroBot/1.0"
}


# ==========================================================
# TRADUCAO PARA PORTUGUES BRASILEIRO
# ==========================================================

def translate_pt(text):
    if not text:
        return text

    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={
                "client": "gtx",
                "sl": "auto",
                "tl": "pt-BR",
                "dt": "t",
                "q": text[:4500]
            },
            headers=HEADERS,
            timeout=20
        )

        response.raise_for_status()
        data = response.json()

        translated = "".join(
            part[0] for part in data[0]
            if part and part[0]
        )

        return translated.strip() if translated else text

    except Exception as e:
        print("Falha na traducao:", e)
        return text


# ==========================================================
# HISTORICO
# ==========================================================

def load_state():
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    return {
        "sent_links": [],
        "last_valuation_sent": {}
    }


STATE = load_state()


def save_state():
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(STATE, f, ensure_ascii=False, indent=2)


def register_link(link):
    if link:
        STATE["sent_links"].append(link)
        STATE["sent_links"] = STATE["sent_links"][-300:]


def already_sent_valuation(symbol):
    last = STATE["last_valuation_sent"].get(symbol)

    if not last:
        return False

    try:
        previous = datetime.fromisoformat(last)
        return (
            datetime.now(timezone.utc) - previous
            < timedelta(days=7)
        )
    except Exception:
        return False


# ==========================================================
# NOTICIAS
# ==========================================================

def clean_text(value):
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def fetch_news(query, language="en-US",
               country="US", edition="US:en"):

    params = {
        "q": query + " when:1d",
        "hl": language,
        "gl": country,
        "ceid": edition
    }

    url = "https://news.google.com/rss/search?" + urlencode(params)

    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=25
        )
        response.raise_for_status()

        root = ET.fromstring(response.content)
        items = []
        now = datetime.now(timezone.utc)

        for item in root.findall(".//item"):

            title = clean_text(item.findtext("title"))
            link = item.findtext("link")
            description = clean_text(
                item.findtext("description")
            )
            pub_date = item.findtext("pubDate")

            if not title or not link or not pub_date:
                continue

            try:
                published = parsedate_to_datetime(pub_date)

                if published.tzinfo is None:
                    published = published.replace(
                        tzinfo=timezone.utc
                    )

                published = published.astimezone(timezone.utc)

            except Exception:
                continue

            age = now - published

            if age < timedelta(0) or age > timedelta(hours=NEWS_HOURS):
                continue

            source_element = item.find("source")

            source = (
                source_element.text
                if source_element is not None
                and source_element.text
                else urlparse(link).netloc
            )

            items.append({
                "title": title,
                "link": link,
                "description": description,
                "published": published,
                "source": source
            })

        return sorted(
            items,
            key=lambda x: x["published"],
            reverse=True
        )

    except Exception as e:
        print("Erro na pesquisa de noticias:", e)
        return []


def get_new_news(query, language="en-US",
                 country="US", edition="US:en"):

    articles = fetch_news(
        query, language, country, edition
    )

    for article in articles:
        if article["link"] not in STATE["sent_links"]:
            register_link(article["link"])
            return article

    return None


def news_block(section, article):

    if not article:
        return (
            f"{section} | Ultimas 24 horas\n"
            "Nenhuma noticia nova e relevante identificada.\n"
            "Monitoramento continua ativo."
        )

    title = translate_pt(article["title"])[:175]
    description = translate_pt(
        article["description"]
    )[:210]

    source = article["source"][:65]

    published = article["published"].astimezone(TZ)

    date_text = published.strftime("%d/%m/%Y %H:%M")

    return (
        f"{section} | {date_text}\n"
        f"{title}\n"
        f"{description} | Fonte: {source}\n\n"
        f"{article['link']}"
    )


# ==========================================================
# 1. WISE
# ==========================================================

def monitor_wise():

    query = (
        '("Wise" OR "Wise plc" OR "Wise Platform") '
        '(Brasil OR Brazil OR Pix OR remessas OR '
        'Banco Central OR regulation OR financial)'
    )

    article = get_new_news(
        query,
        language="pt-BR",
        country="BR",
        edition="BR:pt-419"
    )

    return news_block("WISE", article)


# ==========================================================
# 2. BITCOIN
# ==========================================================

def get_bitcoin_price():

    try:
        response = requests.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={
                "ids": "bitcoin",
                "vs_currencies": "usd",
                "include_24hr_change": "true"
            },
            headers=HEADERS,
            timeout=20
        )

        response.raise_for_status()

        data = response.json()["bitcoin"]

        return (
            float(data["usd"]),
            float(data["usd_24h_change"])
        )

    except Exception as e:
        print("CoinGecko indisponivel:", e)

    try:
        history = yf.Ticker("BTC-USD").history(period="2d")

        if len(history) >= 2:
            previous = float(history["Close"].iloc[-2])
            current = float(history["Close"].iloc[-1])

            variation = (
                (current / previous) - 1
            ) * 100

            return current, variation

    except Exception as e:
        print("Yahoo Bitcoin indisponivel:", e)

    return None, None


def monitor_bitcoin():

    query = (
        'Bitcoin OR BTC '
        '(ETF OR regulation OR institutional OR adoption '
        'OR SEC OR cryptocurrency)'
    )

    article = get_new_news(
        query,
        language="en-US",
        country="US",
        edition="US:en"
    )

    if article:
        return news_block("BITCOIN", article)

    price, variation = get_bitcoin_price()

    if price is None:
        return (
            "BITCOIN | Mercado\n"
            "Noticias e cotacao temporariamente indisponiveis.\n"
            "Nova consulta na proxima execucao."
        )

    direction = "alta" if variation >= 0 else "queda"

    return (
        "BITCOIN | USD/BTC\n"
        f"Preco: US$ {price:,.2f}\n"
        f"Variacao em 24h: {variation:+.2f}% ({direction})\n"
        "Fonte: CoinGecko\n\n"
        "https://www.coingecko.com/en/coins/bitcoin"
    )


# ==========================================================
# 3. BLUE CHIPS - BOLSAS E VALUATION
# ==========================================================

def get_quote(symbol):

    try:
        history = yf.Ticker(symbol).history(
            period="5d",
            interval="1d",
            auto_adjust=False
        )

        closes = history["Close"].dropna()

        if len(closes) < 2:
            return None

        previous = float(closes.iloc[-2])
        current = float(closes.iloc[-1])

        if previous <= 0:
            return None

        variation = (
            (current / previous) - 1
        ) * 100

        return {
            "symbol": symbol,
            "price": current,
            "variation": variation
        }

    except Exception as e:
        print(f"Erro na cotacao {symbol}: {e}")
        return None


def get_index_summary():

    indices = [
        ("NASDAQ Composite", "^IXIC"),
        ("Dow Jones", "^DJI")
    ]

    results = []

    for name, symbol in indices:

        quote = get_quote(symbol)

        if quote:
            results.append(
                f"{name}: {quote['price']:,.2f} "
                f"({quote['variation']:+.2f}%)"
            )
        else:
            results.append(
                f"{name}: cotacao indisponivel"
            )

    return results


# ==========================================================
# VALUATION DCF
# ==========================================================

def find_row_values(frame, keyword):

    if frame is None or frame.empty:
        return None

    for index in frame.index:

        name = str(index).lower()

        if keyword.lower() in name:

            try:
                values = (
                    frame.loc[index]
                    .dropna()
                    .iloc[:4]
                )

                return [float(v) for v in values]

            except Exception:
                return None

    return None


def get_fcf_ttm(ticker):

    frame = ticker.quarterly_cashflow

    if frame is None or frame.empty:
        return None

    try:
        frame = frame.reindex(
            sorted(frame.columns, reverse=True),
            axis=1
        )
    except Exception:
        pass

    direct = find_row_values(
        frame, "free cash flow"
    )

    if direct and len(direct) >= 4:
        return sum(direct[:4])

    operating = find_row_values(
        frame, "operating cash flow"
    )

    if not operating or len(operating) < 4:
        return None

    capex = find_row_values(
        frame, "capital expenditure"
    )

    if not capex or len(capex) < 4:
        return None

    total_ocf = sum(operating[:4])
    total_capex = sum(capex[:4])

    if total_capex < 0:
        return total_ocf + total_capex

    return total_ocf - total_capex


def calculate_dcf(fcf, shares, cash, debt):

    if fcf <= 0 or shares <= 0:
        return None

    if DISCOUNT_RATE <= TERMINAL_GROWTH:
        return None

    present_value = 0

    for year in range(1, 6):

        future_fcf = fcf * (
            (1 + GROWTH_RATE) ** year
        )

        present_value += (
            future_fcf /
            ((1 + DISCOUNT_RATE) ** year)
        )

    year_five_fcf = fcf * (
        (1 + GROWTH_RATE) ** 5
    )

    terminal_value = (
        year_five_fcf * (1 + TERMINAL_GROWTH)
        / (DISCOUNT_RATE - TERMINAL_GROWTH)
    )

    present_terminal = (
        terminal_value /
        ((1 + DISCOUNT_RATE) ** 5)
    )

    equity_value = (
        present_value + present_terminal + cash - debt
    )

    return equity_value / shares


def evaluate_stock(symbol):

    try:
        stock = yf.Ticker(symbol)
        info = stock.info

        price = info.get("currentPrice")

        if not price:

            history = stock.history(period="5d")

            if history.empty:
                return None

            price = float(
                history["Close"].dropna().iloc[-1]
            )

        shares = info.get("sharesOutstanding")
        market_cap = info.get("marketCap")

        if not shares and market_cap and price:
            shares = market_cap / price

        if not shares:
            return None

        cash = float(info.get("totalCash") or 0)
        debt = float(info.get("totalDebt") or 0)

        fcf = get_fcf_ttm(stock)

        if fcf is None or fcf <= 0:
            return None

        fair_value = calculate_dcf(
            fcf,
            float(shares),
            cash,
            debt
        )

        if fair_value is None or fair_value <= 0:
            return None

        price = float(price)

        margin = (
            (fair_value - price) / fair_value
        )

        return {
            "symbol": symbol,
            "name": info.get("longName", symbol),
            "price": price,
            "fair_value": fair_value,
            "margin": margin
        }

    except Exception as e:
        print(f"Erro ao avaliar {symbol}: {e}")
        return None


# ==========================================================
# MAIOR MOVIMENTACAO ENTRE AS BLUE CHIPS
# ==========================================================

def get_biggest_stock_movement():

    movements = []

    for symbol in WATCHLIST:

        quote = get_quote(symbol)

        if quote:
            movements.append(quote)

    if not movements:
        return None

    return max(
        movements,
        key=lambda x: abs(x["variation"])
    )


# ==========================================================
# RELATORIO BLUE CHIPS
# ==========================================================

def monitor_bluechips():

    index_data = get_index_summary()

    candidates = []

    for symbol in WATCHLIST:

        result = evaluate_stock(symbol)

        if not result:
            continue

        if (
            result["margin"] >= MIN_MARGIN_OF_SAFETY
            and not already_sent_valuation(symbol)
        ):
            candidates.append(result)

    # Sempre mostra NASDAQ e Dow Jones.
    lines = ["BLUE CHIPS | MERCADO AMERICANO"]

    lines.extend(index_data)

    # Prioridade para oportunidade de valuation.
    if candidates:

        best = max(
            candidates,
            key=lambda x: x["margin"]
        )

        symbol = best["symbol"]

        STATE["last_valuation_sent"][symbol] = (
            datetime.now(timezone.utc).isoformat()
        )

        lines.append(
            f"OPORTUNIDADE: {best['name']} ({symbol})"
        )

        lines.append(
            f"Preco: US$ {best['price']:.2f} | "
            f"Valor justo estimado: US$ "
            f"{best['fair_value']:.2f}"
        )

        lines.append(
            f"Desconto estimado: "
            f"{best['margin'] * 100:.1f}%"
        )

    else:

        # Sem oportunidade: mostra a acao com
        # maior variacao absoluta entre as monitoradas.
        movement = get_biggest_stock_movement()

        if movement:

            direction = (
                "alta"
                if movement["variation"] >= 0
                else "queda"
            )

            lines.append(
                f"Maior movimentacao: "
                f"{movement['symbol']} - "
                f"{direction} de "
                f"{movement['variation']:+.2f}%"
            )

            lines.append(
                f"Preco da acao: "
                f"US$ {movement['price']:.2f}"
            )

        else:

            lines.append(
                "Cotacoes individuais temporariamente indisponiveis."
            )

        lines.append(
            "Nenhuma oportunidade DCF com desconto de 20% ou mais."
        )

    lines.append(
        "Fonte: Yahoo Finance | Ultimo pregao disponivel"
    )

    return "\n".join(lines)


# ==========================================================
# ENVIO TELEGRAM
# ==========================================================

def send_telegram(chat_id, message):

    url = (
        f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    )

    response = requests.post(
        url,
        json={
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": True
        },
        timeout=30
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(str(result))


# ==========================================================
# EXECUCAO PRINCIPAL
# ==========================================================

def main():

    print("Iniciando Meu Dinheiro - Bot de Edmilson")

    wise = monitor_wise()
    bitcoin = monitor_bitcoin()
    bluechips = monitor_bluechips()

    report = (
        wise + "\n\n"
        + bitcoin + "\n\n"
        + bluechips
    )

    print(report)

    for chat_id in CHAT_IDS:

        try:
            send_telegram(chat_id, report)
            print(f"Relatorio enviado para {chat_id}")

        except Exception as e:
            print(f"Erro ao enviar para {chat_id}: {e}")
            raise

    save_state()

    print("Execucao concluida.")


if __name__ == "__main__":
    main()
