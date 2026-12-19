# Trade/gui.py
import builtins
from datetime import datetime
import math
import re
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from PIL import Image, ImageTk

from trading_game.application.game import ADMIN_PLAYER_NAMES
from trading_game.config import DEFAULT_PATHS, DEFAULT_START_CASH
from trading_game.domain.achievements import ACHIEVEMENT_CATEGORIES
from trading_game.domain.casino import CasinoOutcome
from trading_game.domain.progression import (
    BRANCHES, BRANCH_NODES, CENTER, GENERAL, TRUNK, UPGRADE_BY_ID,
)
from trading_game.domain.technical_analysis import format_indicator
from trading_game.infrastructure.savegames import JsonSaveGameRepository, SaveGameError
from trading_game.presentation.Tutorial import TutorialOverlay


ADMIN_CODE_FILE = DEFAULT_PATHS.data_dir / "admin_code.local"


def _admin_save_requires_code(player_name):
    return " ".join(str(player_name or "").split()).casefold() in ADMIN_PLAYER_NAMES


def _admin_save_code_is_valid(value):
    if not value:
        return False
    try:
        code = ADMIN_CODE_FILE.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return False
    return bool(code) and value.strip() == code


def _format_large_quantity(value):
    if value is None:
        return "N/A"
    number = float(value)
    for divisor, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if number >= divisor:
            return f"{number / divisor:.2f}{suffix}"
    return f"{number:,.0f}"


def _format_supply_quantity(asset):
    quantity = _format_large_quantity(asset.total_units)
    index = asset.supply_index()
    return f"{quantity}  |  {'N/A' if index is None else f'{index:.1f}'}"


def _format_compact_currency(value):
    number = float(value)
    for divisor, suffix in (
        (1_000_000_000, "B"),
        (1_000_000, "M"),
        (1_000, "K"),
    ):
        if abs(number) >= divisor:
            return f"${number / divisor:.1f}{suffix}"
    return f"${number:,.0f}"


def _annualized_trend_percent(daily_drift):
    return ((1.0 + float(daily_drift)) ** 365 - 1.0) * 100.0


def _annualized_volatility_percent(daily_volatility):
    return float(daily_volatility) * math.sqrt(365.0) * 100.0


def _normalize_price_history(history):
    """Return one percentage-performance point per real market day."""
    prices_by_day = {}
    for day, price in history:
        value = float(price)
        if value > 0:
            prices_by_day[int(day)] = value
    ordered = sorted(prices_by_day.items())
    if not ordered:
        return []
    base_price = ordered[0][1]
    return [
        (day, (price / base_price - 1.0) * 100.0, price)
        for day, price in ordered
    ]


class _RoundedCard(tk.Canvas):
    """Canvas-backed card providing rounded corners around regular Tk widgets."""

    def __init__(self, parent, radius=12, padding=7):
        background = ttk.Style(parent).lookup("TFrame", "background") or "#f0f0f0"
        super().__init__(
            parent,
            background=background,
            highlightthickness=0,
            borderwidth=0,
        )
        self.radius = radius
        self.padding = padding
        self.content = tk.Frame(self, background="#ffffff")
        self._content_window = self.create_window(
            padding, padding, anchor="nw", window=self.content
        )
        self.bind("<Configure>", self._redraw_card)

    def _redraw_card(self, event):
        width, height = max(2, event.width), max(2, event.height)
        radius = min(self.radius, width / 2, height / 2)
        points = (
            radius, 1, width - radius, 1, width - 1, 1,
            width - 1, radius, width - 1, height - radius,
            width - 1, height - 1, width - radius, height - 1,
            radius, height - 1, 1, height - 1,
            1, height - radius, 1, radius, 1, 1,
        )
        self.delete("rounded_background")
        self.create_polygon(
            points,
            smooth=True,
            splinesteps=24,
            fill="#ffffff",
            outline="#c9d0d8",
            width=1,
            tags="rounded_background",
        )
        self.tag_lower("rounded_background")
        self.itemconfigure(
            self._content_window,
            width=max(1, width - 2 * self.padding),
            height=max(1, height - 2 * self.padding),
        )


class TkDashboard:
    """Dashboard GUI sans dépendances externes, basé sur Tkinter, avec boutons d'actions."""
    def __init__(self, game: "Game"):
        self.game = game
        self.root = tk.Tk()
        self.root.title("Market Rivals — Financial Confrontation")
        self.root.geometry("1100x820")
        self._init_auto_next_state()
        self._save_error_reported = False
        self._session_started = False
        self._active_save_slot = None
        self._save_slots = {}
        self._save_slot_migration_error = ""
        self._initialize_save_slots()
        self.news_flash_enabled = True
        
        # Paramètres joueur
        self.start_cash_var = tk.StringVar(value=str(int(DEFAULT_START_CASH)))
        self.player_name_var = tk.StringVar(value=self.game.player_name)

        # Conteneur de pages (stacked frames)
        self.container = ttk.Frame(self.root)
        self.container.grid(row=0, column=0, sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        # Variables UI
        self.stats_var = tk.StringVar(value="Stats...")
        self.pos_var = tk.StringVar(value="Positions...")
        self.prices_var = tk.StringVar(value="Prices...")
        self.asset_type_var   = tk.StringVar(value="")  # ex: "Stock"
        self.asset_ticker_var = tk.StringVar(value="")  # ex: "AAPL"
        self.asset_var        = tk.StringVar(value="")  # gardé pour BUY/SELL: "Type:Ticker"
        self.qty_var          = tk.IntVar(value=1)
        self.seed_var = tk.StringVar(value="")  # champ SEED optionnel

        # état des charts
        self.equity_curve = []   # liste (day, value)
        self.asset_hist   = {}   # "Type:Ticker" -> [(day, price)]

        # pour l'equity chart (overlay & state)
        self._overlay_created = False
        self._chart_state = None

        # News: historique complet + set anti-doublon
        self.all_news = []                 # liste de dicts
        self._news_records_by_sig = {}     # sig -> dict record (référence dans all_news)
        self._prev_active_sigs = set()     # signatures vues au tick précédent

        # Registre des pages et helper pour switch
        self.pages = {}
        # Crée les pages
        self._build_menu_page()
        self._build_terminal_page()
        self._build_dashboard_page()
        self._build_assets_page()
        self._build_news_page()
        self._build_positions_page()
        self._build_achievements_page()
        self._build_rivals_page()
        self._build_casino_page()
        self._build_recovery_page()
        self._build_progression_page()
        self._build_trader_page()
        self._build_bank_page()
        # Affiche la page d'accueil
        self._show("menu")

        # Rafraîchissement périodique
        self._tick()

        # Fermeture propre
        self.root.protocol("WM_DELETE_WINDOW", self._quit)
        
        # Tutorial 
        self._tutorial_running = False   # bloque les doubles lancements


    def _prompt_tutorial(self):
        # déjà en cours ? on ignore
        if self._tutorial_running:
            return

        try:
            go = messagebox.askyesno(
                "Tutorial",
                "Would you like to follow a quick tutorial of the interface?",
                parent=self.root
            )
        except Exception:
            go = False  # si la messagebox échoue, on n’ouvre pas le tuto

        if not go:
            # L’utilisateur refuse : on s’assure que tout est réactivé et focus
            try:
                self.root.grab_release()
            except Exception:
                pass
            try:
                self.root.focus_set()
            except Exception:
                pass
            return 
        

        # OK pour le tuto
        self._tutorial_running = True
        steps = [
            {"title": "Welcome", "text": "We will quickly introduce you to the interface."},
            {"title": "Time Management", "text": "The \"NEXT (Advance Day)\" button allows the game to progress by one day. The values of the different assets will then update.\n\nThe \"AUTO-NEXT\" button allows the player to automatically skip days.\n\nThe \"Speed (ms)\" menu allows the player to adjust the speed at which days progress in automatic mode. The number corresponds to the time interval in milliseconds between two days."},
            {"title": "Buying and Selling", "text": "The dropdown menu \"Type\" lets you select the category of asset you want to buy (real estate, stocks, ETFs, government bonds).\n\nThe dropdown menu \"Asset\" then allows you to choose the specific asset to buy within the selected category from \"Type\".\n\n The \"Qty\" field lets you set how many units of the asset you want to buy at once."},
            {"title": "Important Tools", "text": "The \"ASSETS\" button takes you to a page that provides information about each asset in the game.\n\nThe \"BANK\" button leads to a page where you can borrow or deposit money."},
            {"title": "Game Assistance", "text": "The \"LAST TRADE\" button displays the last ten buy/sell transactions in the terminal.\n\nThe \"PRICES\" button shows the current prices of various financial products in the terminal for the current in-game day.\n\nThe \"POSITIONS\" button takes you to a page that summarizes all the assets you currently own."},
            {"title": "Let's go!", "text": "You are ready. Have fun!"}
        ]
        self._tutorial = TutorialOverlay(self.root, steps, on_close=self._on_tutorial_closed)
        try:
            self._tutorial.start()  # prend un grab → le reste est “disabled”
        except Exception:
            # si quelque chose rate, on nettoie proprement
            self._on_tutorial_closed()


    def _on_tutorial_closed(self):
        # appelé quand le tuto se ferme (fin ou Ignorer)
        self._tutorial_running = False
        try:
            self.root.grab_release()
        except Exception:
            pass
        try:
            self.root.focus_set()
        except Exception:
            pass

    # ---------- Actions de boutons ----------
    def _emit_ok(self, msg: str):
        # petit helper: message court dans le log
        self._print_to_log(msg)

    def _save_metadata(self):
        return {
            "equity_curve": self.equity_curve,
            "asset_hist": self.asset_hist,
            "all_news": self.all_news,
            "news_flash_enabled": self.news_flash_enabled,
        }

    def _initialize_save_slots(self):
        """Prepare three GUI save slots and preserve the former single save."""
        legacy_store = self.game.save_store
        if not isinstance(legacy_store, JsonSaveGameRepository):
            return
        legacy_path = legacy_store.path
        self._save_slots = {
            slot: JsonSaveGameRepository(
                legacy_path.with_name(f"{legacy_path.stem}_slot_{slot}{legacy_path.suffix}")
            )
            for slot in range(1, 4)
        }
        migration_marker = legacy_path.with_name("savegame_slots_initialized")
        first_slot = self._save_slots[1]
        if (
            not migration_marker.exists()
            and legacy_store.exists()
            and not first_slot.exists()
        ):
            try:
                first_slot.path.parent.mkdir(parents=True, exist_ok=True)
                first_slot.path.write_bytes(legacy_path.read_bytes())
            except OSError as exc:
                self._save_slot_migration_error = str(exc)
        if not self._save_slot_migration_error and not migration_marker.exists():
            try:
                migration_marker.write_text("Save slots initialized.\n", encoding="utf-8")
            except OSError as exc:
                self._save_slot_migration_error = str(exc)
        # A GUI session must explicitly select a slot before it can save.
        self.game.save_store = None

    def _activate_save_slot(self, slot):
        repository = self._save_slots.get(int(slot))
        if repository is None:
            raise ValueError("Choose a save slot between 1 and 3")
        self._active_save_slot = int(slot)
        self.game.save_store = repository

    def _has_any_save_slot(self):
        return any(repository.exists() for repository in self._save_slots.values())

    def _refresh_menu_save_buttons(self):
        if hasattr(self, "_continue_btn"):
            self._continue_btn.configure(
                state="normal" if self._has_any_save_slot() else "disabled"
            )

    def _autosave(self):
        if not self._session_started:
            return
        try:
            self.game.achievements.evaluate(self.game)
            self.game.cmd_save(metadata=self._save_metadata())
            self._save_error_reported = False
        except Exception as exc:
            if not self._save_error_reported:
                self._print_to_log(f"Autosave unavailable: {exc}")
                messagebox.showerror("Autosave problem", str(exc), parent=self.root)
                self._save_error_reported = True

    def _resume_game(self, slot=None):
        if slot is None:
            self._open_save_slot_dialog("continue")
            return
        try:
            self._activate_save_slot(slot)
            metadata = self.game.cmd_load()
            self._session_started = True
            self.start_cash_var.set(str(int(self.game.portfolio.start_value)))
            self.player_name_var.set(self.game.player_name)
            self.seed_var.set("" if self.game.seed is None else str(self.game.seed))
            self.equity_curve = [tuple(point) for point in metadata.get("equity_curve", [])]
            self.asset_hist = {
                symbol: [tuple(point) for point in history]
                for symbol, history in metadata.get("asset_hist", {}).items()
            }
            # Older saves kept chart history only in GUI metadata. Promote it to
            # the market history used by the Technical Analysis Station.
            for symbol, history in self.asset_hist.items():
                if len(self.game.market.price_history.get(symbol, [])) <= 1 and history:
                    self.game.market.price_history[symbol] = [
                        (int(day), float(price)) for day, price in history
                    ]
            self.all_news = list(metadata.get("all_news", []))
            self.news_flash_enabled = bool(metadata.get("news_flash_enabled", True))
            self._update_news_flash_button()
            self._news_records_by_sig.clear()
            self._prev_active_sigs.clear()
            for record in self.all_news:
                asset_type, ticker = record["symbol"].split(":", 1)
                signature = (
                    asset_type, ticker,
                    round(float(record["drift_shift"]), 8),
                    round(float(record["vol_mult"]), 8),
                )
                self._news_records_by_sig[signature] = record
                self._prev_active_sigs.add(signature)
            if not self.equity_curve:
                self._push_equity_point()
            if not self.asset_hist:
                day = self.game.market.day
                self.asset_hist = {
                    symbol: [(day, float(price))]
                    for symbol, price in self.game.market.snapshot().items()
                }
            self._rebuild_type_tabs()
            self._refresh_assets_page()
            self._refresh_positions_page()
            self._refresh_achievements_page(force=True)
            self._refresh_rivals_page(force=True)
            self._refresh_casino_page()
            self._refresh_bank_page()
            self._refresh_news_page()
            self._redraw_chart()
            self._show("dashboard")
            self._print_to_log(
                f"Save slot {slot} resumed at day {self.game.market.day}."
            )
            self.root.after_idle(self._maybe_show_brain_teaser)
        except Exception as exc:
            self._active_save_slot = None
            self.game.save_store = None
            self._session_started = False
            messagebox.showerror("Continue", str(exc))

    def _buy(self):
        try:
            ticker = self.asset_var.get()
            qty = int(self.qty_var.get())
            type, tk = ticker.split(":", 1)
            preview = self.game.preview_player_order(tk, type, qty, "BUY")
            if not self._confirm_large_order(preview):
                return
            info = self.game.cmd_buy([type, tk, str(qty)])
            price_u = round(info["exec_price"], 2)
            self._print_to_log(
                f"BUY {info['qty']} {info['symbol']} @ {price_u:.2f}/u | Fee {info['fee']:.2f}"
            )
            self._push_equity_point()
            self._redraw_chart()
            self._refresh_order_limits()
            self._autosave()
        except Exception as e:
            messagebox.showerror("BUY", str(e))

    def _sell(self):
        try:
            ticker = self.asset_var.get()
            qty = int(self.qty_var.get())
            type, tk = ticker.split(":", 1)
            preview = self.game.preview_player_order(tk, type, qty, "SELL")
            if not self._confirm_large_order(preview):
                return
            info = self.game.cmd_sell([type, tk, str(qty)])
            price_u = round(info["exec_price"], 2)
            self._print_to_log(
                f"SELL {info['qty']} {info['symbol']} @ {price_u:.2f}/u | Fee {info['fee']:.2f}")
            self._push_equity_point()
            self._redraw_chart()
            self._refresh_order_limits()
            self._autosave()
        except Exception as e:
            messagebox.showerror("SELL", str(e))

    def _confirm_large_order(self, preview):
        if float(preview["capital_share_pct"]) < 5.0:
            return True

        popup = tk.Toplevel(self.root)
        popup.title(f"Confirm {preview['side']}")
        popup.transient(self.root)
        popup.resizable(False, False)
        popup.configure(background="#f7f8fa")
        result = {"confirmed": False}

        body = tk.Frame(popup, background="#f7f8fa", padx=20, pady=16)
        body.pack(fill="both", expand=True)
        side_color = "#256f3a" if preview["side"] == "BUY" else "#9b2c2c"
        tk.Label(
            body,
            text=f"Confirm {preview['side']} order",
            background="#f7f8fa",
            foreground=side_color,
            font=("Segoe UI", 14, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        tk.Label(
            body,
            text=f"This order represents {preview['capital_share_pct']:.2f}% of your total capital.",
            background="#f7f8fa",
            foreground="#5a6572",
            font=("Segoe UI", 9),
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(3, 12))

        ownership = preview["resulting_ownership"]
        ownership_text = "N/A" if ownership is None else f"{ownership:.4f}%"
        total_label = "Estimated total cost" if preview["side"] == "BUY" else "Estimated net proceeds"
        rows = (
            ("Asset", preview["symbol"]),
            ("Quantity", f"{preview['qty']:,}"),
            ("Market price", f"${preview['mid']:,.4f}"),
            ("Estimated execution", f"${preview['estimated_price']:,.4f}"),
            ("Estimated slippage", f"${preview['slip_total']:,.2f}"),
            ("Estimated fees", f"${preview['fee']:,.2f}"),
            (total_label, f"${preview['total']:,.2f}"),
            ("Ownership after order", ownership_text),
        )
        for row_index, (label, value) in enumerate(rows, start=2):
            tk.Label(
                body,
                text=label,
                background="#f7f8fa",
                foreground="#586473",
                font=("Segoe UI", 9),
                anchor="w",
            ).grid(row=row_index, column=0, sticky="w", pady=2)
            tk.Label(
                body,
                text=value,
                background="#f7f8fa",
                foreground="#1f2d3d",
                font=("Segoe UI", 9, "bold"),
                anchor="e",
            ).grid(row=row_index, column=1, sticky="e", padx=(30, 0), pady=2)

        actions = ttk.Frame(body)
        actions.grid(row=len(rows) + 2, column=0, columnspan=2, sticky="ew", pady=(14, 0))

        def finish(confirmed):
            result["confirmed"] = confirmed
            popup.destroy()

        ttk.Button(actions, text="Cancel", command=lambda: finish(False)).pack(side="right")
        confirm_button = ttk.Button(
            actions,
            text=f"Confirm {preview['side']}",
            command=lambda: finish(True),
        )
        confirm_button.pack(side="right", padx=(0, 8))
        popup.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        popup.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - popup.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - popup.winfo_reqheight()) // 2
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.grab_set()
        confirm_button.focus_set()
        self.root.wait_window(popup)
        return result["confirmed"]

    def _refresh_order_limits(self):
        if not hasattr(self, "_order_availability_var"):
            return
        try:
            asset_type, ticker = self.asset_var.get().split(":", 1)
            buyable = self.game.max_player_buy_quantity(ticker, asset_type)
            sellable = self.game.portfolio.max_sell_quantity(ticker, asset_type)
            self._max_buyable_qty = buyable
            self._max_sellable_qty = sellable
            self._order_availability_var.set(
                f"Available — Buy: {buyable:,}   |   Sell: {sellable:,}"
            )
            self.qty_spin.configure(to=max(1_000_000, buyable, sellable, 1))
        except (KeyError, ValueError):
            self._max_buyable_qty = 0
            self._max_sellable_qty = 0
            self._order_availability_var.set("Available — Buy: 0   |   Sell: 0")

    def _set_quick_order_quantity(self, side, fraction):
        self._refresh_order_limits()
        maximum = self._max_buyable_qty if side == "BUY" else self._max_sellable_qty
        if maximum <= 0:
            messagebox.showinfo(side, f"No quantity is currently available to {side.lower()}.")
            return
        quantity = maximum if fraction >= 1 else max(1, int(maximum * fraction))
        self.qty_var.set(quantity)

    def _record_active_news(self):
        """
        Ajoute une news à l'historique seulement le jour où elle APPARAÎT.
        On merge/étend la fin si besoin, sans créer de doublon.
        """
        day_now = self.game.market.day
        active_sigs = set()

        for n in getattr(self.game.market, "active_news", []):
            if (
                getattr(n, "is_secondary", False)
                and not self.game.progression.has_capability("sector_intelligence")
            ):
                continue
            # signature stable d'une news
            sig = (
                n.type_asset, n.ticker,
                round(float(n.drift_shift), 8),
                round(float(n.vol_mult), 8)
            )
            active_sigs.add(sig)

            # première apparition -> créer un record
            if sig not in self._prev_active_sigs:
                start = int(getattr(n, "start_day", day_now))
                # on préfère duration, sinon days_remaining (au moment de l'apparition)
                duration = int(getattr(n, "duration", getattr(n, "days_remaining", 0)))
                if duration < 0:
                    duration = 0
                end_day = start + duration

                rec = {
                    "start_day": start,
                    "end_day":   end_day,
                    "symbol":    f"{n.type_asset}:{n.ticker}",
                    "title":     getattr(n, "title", ""),
                    "drift_shift": float(n.drift_shift),
                    "vol_mult":    float(n.vol_mult),
                    "initial_shock": float(getattr(n, "initial_shock", 0.0)),
                    "event_id": str(getattr(n, "event_id", "")),
                    "is_secondary": bool(getattr(n, "is_secondary", False)),
                    "source_symbol": str(getattr(n, "source_symbol", "")),
                    "origin": str(getattr(n, "origin", "market")),
                }
                self.all_news.append(rec)
                self._news_records_by_sig[sig] = rec
                
                self._print_to_log(
                    f"NEWS {rec['symbol']}: {rec.get('title') or 'Breaking news'}"
                )
                self._show_news_flash(rec)
            else:
                # si la lib expose une durée plus longue que prévu, on étend
                rec = self._news_records_by_sig.get(sig)
                if rec is not None:
                    start_guess = rec["start_day"]
                    duration = int(getattr(n, "duration", getattr(n, "days_remaining", 0)))
                    if duration < 0:
                        duration = 0
                    rec["end_day"] = max(rec["end_day"], start_guess + duration)

        # mémorise l'ensemble pour la prochaine itération
        self._prev_active_sigs = active_sigs

    def _maybe_show_brain_teaser(self):
        manager = self.game.brain_teasers
        if manager.active is None and not self.game.brain_teaser_due():
            return
        previous = getattr(self, "_brain_teaser_popup", None)
        if previous is not None and previous.winfo_exists():
            previous.lift()
            return
        popup = tk.Toplevel(self.root)
        self._brain_teaser_popup = popup
        popup.title("Milestone Brain Teaser")
        popup.geometry("860x680")
        popup.minsize(740, 580)
        popup.configure(background="#091c18")
        popup.transient(self.root)
        popup.grab_set()

        shell = tk.Frame(
            popup, background="#102a23", padx=24, pady=20,
            highlightbackground="#d0a84c", highlightthickness=2,
        )
        shell.pack(fill="both", expand=True, padx=14, pady=14)
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(2, weight=1)

        tk.Label(
            shell, text="MILESTONE CHALLENGE", background="#102a23",
            foreground="#e6bd5d", font=("Segoe UI", 20, "bold"),
        ).grid(row=0, column=0, sticky="w")
        self._brain_teaser_subtitle_var = tk.StringVar()
        tk.Label(
            shell, textvariable=self._brain_teaser_subtitle_var,
            background="#102a23", foreground="#9fb8af",
            font=("Segoe UI", 10),
        ).grid(row=1, column=0, sticky="w", pady=(2, 12))
        content_holder = tk.Frame(shell, background="#102a23")
        content_holder.grid(row=2, column=0, sticky="nsew")
        content_holder.columnconfigure(0, weight=1)
        content_holder.rowconfigure(0, weight=1)
        content_canvas = tk.Canvas(
            content_holder, background="#102a23", highlightthickness=0,
            borderwidth=0,
        )
        content_canvas.grid(row=0, column=0, sticky="nsew")
        content_scrollbar = ttk.Scrollbar(
            content_holder, orient="vertical", command=content_canvas.yview
        )
        content_canvas.configure(yscrollcommand=content_scrollbar.set)
        self._brain_teaser_content = tk.Frame(
            content_canvas, background="#102a23"
        )
        content_window = content_canvas.create_window(
            (0, 0), window=self._brain_teaser_content, anchor="nw"
        )
        self._brain_teaser_content.columnconfigure(0, weight=1)

        def resize_brain_teaser_content(event=None):
            if event is not None:
                content_canvas.itemconfigure(
                    content_window, width=max(1, event.width)
                )
            content_canvas.configure(scrollregion=content_canvas.bbox("all"))
            bounds = content_canvas.bbox("all")
            needs_scroll = bool(
                bounds and bounds[3] - bounds[1] > content_canvas.winfo_height() + 2
            )
            if needs_scroll:
                content_scrollbar.grid(row=0, column=1, sticky="ns")
            else:
                content_scrollbar.grid_remove()

        content_canvas.bind("<Configure>", resize_brain_teaser_content)
        self._brain_teaser_content.bind(
            "<Configure>", resize_brain_teaser_content
        )
        self._brain_teaser_canvas = content_canvas

        def skip_and_close():
            try:
                self.game.skip_brain_teaser()
                self._autosave()
            except Exception as exc:
                messagebox.showerror("Brain teaser", str(exc), parent=popup)
                return
            close_popup()

        def close_popup():
            try:
                popup.grab_release()
            except Exception:
                pass
            if popup.winfo_exists():
                popup.destroy()
            if getattr(self, "_brain_teaser_popup", None) is popup:
                self._brain_teaser_popup = None
            self._refresh_all_financial_views()

        self._brain_teaser_close = close_popup
        self._brain_teaser_skip = skip_and_close
        popup.protocol("WM_DELETE_WINDOW", skip_and_close)
        if manager.active is None:
            self._show_brain_teaser_difficulty()
        else:
            self._show_brain_teaser_question(self.game.brain_teaser_active_view())
        popup.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - popup.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - popup.winfo_height()) // 2
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.root.wait_window(popup)

    def _clear_brain_teaser_content(self):
        for child in self._brain_teaser_content.winfo_children():
            child.destroy()
        if hasattr(self, "_brain_teaser_canvas"):
            self._brain_teaser_canvas.yview_moveto(0)

    @staticmethod
    def _bind_dynamic_wrap(widget, container, horizontal_padding=0, minimum=260):
        def update_wrap(event):
            widget.configure(
                wraplength=max(minimum, event.width - horizontal_padding)
            )
        container.bind("<Configure>", update_wrap, add="+")

    def _show_brain_teaser_difficulty(self):
        self._clear_brain_teaser_content()
        day = self.game.market.day
        capital = self.game.portfolio.value(self.game.market)
        rewards = self.game.brain_teaser_reward_preview()
        reward_multiplier = self.game.progression.reward_multiplier()
        self._brain_teaser_subtitle_var.set(
            f"Day {day} · Total capital locked for rewards: ${capital:,.2f}"
        )
        body = self._brain_teaser_content
        tk.Label(
            body,
            text="Choose your risk level",
            background="#102a23", foreground="white",
            font=("Segoe UI", 16, "bold"),
        ).pack(pady=(12, 4))
        tk.Label(
            body,
            text="One question, one choice, one chance. A wrong answer reveals the solution.",
            background="#102a23", foreground="#aec1ba",
            font=("Segoe UI", 10),
        ).pack(pady=(0, 16))
        cards = tk.Frame(body, background="#102a23")
        cards.pack(fill="both", expand=True)
        definitions = (
            ("easy", "EASY", "1%", "Patterns, arithmetic and accessible logic", "#2f8668"),
            ("intermediate", "INTERMEDIATE", "2.5%", "Probability, deduction and optimization", "#b48231"),
            ("difficult", "DIFFICULT", "5%", "Bayes, strategy, number theory and formal logic", "#a4474e"),
        )
        for column, (difficulty, title, percentage, description, accent) in enumerate(definitions):
            cards.columnconfigure(column, weight=1, uniform="teaser_level")
            card = tk.Frame(
                cards, background="#0b211b",
                highlightbackground=accent, highlightthickness=2,
                padx=14, pady=16,
            )
            card.grid(row=0, column=column, sticky="nsew", padx=6, pady=5)
            tk.Label(
                card, text=title, background="#0b211b", foreground=accent,
                font=("Segoe UI", 12, "bold"),
            ).pack()
            tk.Label(
                card,
                text=(
                    percentage
                    if reward_multiplier <= 1.0
                    else f"{percentage} ×{reward_multiplier:.2f}"
                ),
                background="#0b211b", foreground="white",
                font=("Segoe UI", 28, "bold"),
            ).pack(pady=(12, 0))
            tk.Label(
                card, text=f"+${rewards[difficulty]:,.2f}",
                background="#0b211b", foreground="#f1d995",
                font=("Segoe UI", 12, "bold"),
            ).pack(pady=(0, 14))
            tk.Label(
                card, text=description, background="#0b211b", foreground="#a9bbb5",
                font=("Segoe UI", 9), wraplength=180, justify="center",
            ).pack(fill="x", expand=True)
            tk.Button(
                card, text=f"CHOOSE {title}",
                command=lambda level=difficulty: self._choose_brain_teaser(level),
                background=accent, foreground="white", activeforeground="white",
                activebackground=accent, relief="flat", cursor="hand2",
                font=("Segoe UI", 9, "bold"), pady=7,
            ).pack(fill="x", pady=(16, 0))
        tk.Button(
            body, text="SKIP THIS MILESTONE", command=self._brain_teaser_skip,
            background="#263b35", foreground="#c4d1cc", activebackground="#354f47",
            activeforeground="white", relief="flat", padx=18, pady=7,
        ).pack(pady=(12, 0))

    def _choose_brain_teaser(self, difficulty):
        try:
            view = self.game.start_brain_teaser(difficulty)
            self._autosave()
        except Exception as exc:
            messagebox.showerror("Brain teaser", str(exc), parent=self._brain_teaser_popup)
            return
        self._show_brain_teaser_question(view)

    def _show_brain_teaser_question(self, view, feedback=""):
        self._clear_brain_teaser_content()
        level = str(view["difficulty"]).upper()
        self._brain_teaser_subtitle_var.set(
            f"{level} · {view['category']} · Potential reward ${float(view['reward']):,.2f}"
        )
        body = self._brain_teaser_content
        hearts = int(view["hearts"])
        maximum_hearts = self.game.brain_teasers.MAX_HEARTS
        heart_text = "♥ " * hearts + "♡ " * (maximum_hearts - hearts)
        self._brain_teaser_hearts_var = tk.StringVar(value=heart_text.strip())
        tk.Label(
            body, textvariable=self._brain_teaser_hearts_var,
            background="#102a23", foreground="#e95f68",
            font=("Segoe UI Symbol", 22, "bold"),
        ).pack(pady=(2, 8))
        question_card = tk.Frame(
            body, background="#f5f0e4", padx=20, pady=18,
            highlightbackground="#d0a84c", highlightthickness=1,
        )
        question_card.pack(fill="x", pady=(0, 12))
        question_label = tk.Label(
            question_card, text=view["prompt"], background="#f5f0e4",
            foreground="#1b2924", font=("Segoe UI", 12, "bold"),
            justify="left", anchor="w",
        )
        question_label.pack(fill="x")
        self._bind_dynamic_wrap(
            question_label, question_card, horizontal_padding=44
        )
        if feedback:
            tk.Label(
                question_card, text=feedback, background="#f5f0e4",
                foreground="#a63e46", font=("Segoe UI", 9, "bold"),
            ).pack(anchor="w", pady=(10, 0))
        answers = tk.Frame(body, background="#102a23")
        answers.pack(fill="both", expand=True)
        attempted = {int(value) for value in view.get("attempted_indices", [])}
        answer_buttons = []
        for index, choice in enumerate(view["choices"]):
            button = tk.Button(
                answers,
                text=f"{chr(65 + index)}.  {choice}",
                command=lambda selected=index: self._answer_brain_teaser(selected),
                background="#203f35" if index not in attempted else "#5a3034",
                foreground="white",
                activebackground="#315f50", activeforeground="white",
                disabledforeground="#d19b9f",
                state="disabled" if index in attempted else "normal",
                relief="flat", anchor="w", padx=14, pady=9,
                font=("Segoe UI", 10), justify="left", cursor="hand2",
            )
            button.pack(fill="x", pady=3)
            answer_buttons.append(button)
        for button in answer_buttons:
            self._bind_dynamic_wrap(
                button, answers, horizontal_padding=38
            )
        actions = tk.Frame(body, background="#102a23")
        actions.pack(fill="x", pady=(10, 0))
        tk.Button(
            actions, text="SHOW SOLUTION", command=self._reveal_brain_teaser,
            background="#76551b", foreground="white", activebackground="#9a7428",
            activeforeground="white", relief="flat", padx=14, pady=7,
        ).pack(side="left")
        tk.Button(
            actions, text="SKIP", command=self._brain_teaser_skip,
            background="#33463f", foreground="white", activebackground="#496158",
            activeforeground="white", relief="flat", padx=18, pady=7,
        ).pack(side="right")

    def _answer_brain_teaser(self, choice_index):
        try:
            result = self.game.answer_brain_teaser(choice_index)
            self._autosave()
        except Exception as exc:
            messagebox.showerror("Brain teaser", str(exc), parent=self._brain_teaser_popup)
            return
        if result["status"] == "wrong":
            self._show_brain_teaser_question(
                result,
                f"Wrong answer — {result['hearts']} heart{'s' if result['hearts'] != 1 else ''} remaining.",
            )
            return
        self._show_brain_teaser_result(result)

    def _reveal_brain_teaser(self):
        try:
            result = self.game.reveal_brain_teaser()
            self._autosave()
        except Exception as exc:
            messagebox.showerror("Brain teaser", str(exc), parent=self._brain_teaser_popup)
            return
        self._show_brain_teaser_result(result)

    def _show_brain_teaser_result(self, result):
        self._clear_brain_teaser_content()
        self._brain_teaser_popup.protocol(
            "WM_DELETE_WINDOW", self._brain_teaser_close
        )
        status = result["status"]
        if status == "correct":
            title = "CORRECT!"
            subtitle = f"+${float(result['reward_paid']):,.2f} added to cash"
            color = "#62d095"
        elif status == "failed":
            title = "NO HEARTS LEFT"
            subtitle = "The milestone reward is lost."
            color = "#ed7777"
        else:
            title = "SOLUTION REVEALED"
            subtitle = "Viewing the solution forfeits the reward."
            color = "#e2b857"
        self._brain_teaser_subtitle_var.set(
            f"{str(result['difficulty']).upper()} · {result['category']}"
        )
        body = self._brain_teaser_content
        tk.Label(
            body, text=title, background="#102a23", foreground=color,
            font=("Segoe UI", 24, "bold"),
        ).pack(pady=(18, 2))
        tk.Label(
            body, text=subtitle, background="#102a23", foreground="#e8eee9",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(0, 18))
        solution = tk.Frame(
            body, background="#f5f0e4", padx=22, pady=20,
            highlightbackground=color, highlightthickness=2,
        )
        solution.pack(fill="both", expand=True)
        tk.Label(
            solution, text=f"ANSWER\n{result['answer']}",
            background="#f5f0e4", foreground="#1b2924",
            font=("Segoe UI", 14, "bold"), justify="left",
        ).pack(fill="x", anchor="w")
        explanation_label = tk.Label(
            solution, text=result["explanation"],
            background="#f5f0e4", foreground="#42534d",
            font=("Segoe UI", 11), justify="left", anchor="w",
        )
        explanation_label.pack(fill="x", anchor="w", pady=(18, 0))
        self._bind_dynamic_wrap(
            explanation_label, solution, horizontal_padding=48
        )
        tk.Button(
            body, text="CONTINUE", command=self._brain_teaser_close,
            background=color, foreground="#10231d" if status == "correct" else "white",
            activebackground=color, relief="flat", padx=32, pady=9,
            font=("Segoe UI", 10, "bold"),
        ).pack(pady=(16, 0))

    def _refresh_all_financial_views(self):
        self._push_equity_point()
        self._redraw_chart()
        if hasattr(self, "_pos_tv"):
            self._refresh_positions_page()
        if hasattr(self, "_dashboard_rivals_tv"):
            self._refresh_dashboard_rivals()

    def _next(self):
        try:
            progression_was_hidden = not self.game.progression.discovery_announced
            trader_activity_before = len(self.game.trader.activity)
            unresolved_articles = {
                index for index, article in enumerate(self.game.journalism.publications)
                if not article.get("resolution_applied")
            }
            self.game.cmd_next(None)
            resolved_articles = [
                article for index, article in enumerate(self.game.journalism.publications)
                if index in unresolved_articles and article.get("resolution_applied")
            ]
            trader_events = self.game.trader.activity[trader_activity_before:]
            for event in trader_events:
                self._print_to_log(event)
            critical_events = [
                event for event in trader_events
                if "REJECTED" in event or "MARGIN LIQUIDATION" in event
            ]
            if critical_events:
                messagebox.showwarning(
                    "Trader risk event", "\n".join(critical_events), parent=self.root
                )

            if progression_was_hidden and self.game.progression.discovery_announced:
                self._show_progression_discovery()
            for article in resolved_articles:
                self._show_journalism_article_result(article)

            # ensuite le reste :
            self._record_active_news()
            self._push_equity_point()
            self._redraw_chart()


            snap = self.game.market.snapshot()
            day = self.game.market.day
            for ticker, price in snap.items():
                hist = self.asset_hist.setdefault(ticker, [])
                hist.append((day, float(price)))

            # Redessine par TYPE
            types = list(self.game.market.assets.keys())
            for t in types:
                self._redraw_type_chart(t)

            # si les tableaux existent déjà, on les rafraîchit
            if hasattr(self, "_news_tv_active") and hasattr(self, "_news_tv_all"):
                self._refresh_news_page()
            self._refresh_journalism_newsroom()
            self._refresh_trader_tools()
            self._autosave()
            self._maybe_show_brain_teaser()
        except Exception as e:
            messagebox.showerror("NEXT", str(e))

    def _show_log(self):
        try:
            self.game.cmd_log([])  # par défaut 10 dernières
        except Exception as e:
            messagebox.showerror("LOG", str(e))

    def _rebuild_type_tabs(self):
        # détruire l’existant
        for child in self.type_tabs.winfo_children():
            child.destroy()
        self._type_canvases = {}
        self._type_filters = {}

        types = list(self.game.market.assets.keys())
        for t in types:
            tab = ttk.Frame(self.type_tabs)
            tab.columnconfigure(0, weight=1)
            tab.rowconfigure(1, weight=1)
            self.type_tabs.add(tab, text=t)

            # ligne de filtres (checkbox par ticker)
            filt = ttk.Frame(tab)
            filt.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 0))
            self._type_filters[t] = {}
            for idx, tkc in enumerate(sorted(self.game.market.assets[t].keys())):
                var = tk.BooleanVar(value=True)
                cb = ttk.Checkbutton(
                    filt, text=tkc, variable=var,
                    command=lambda ty=t: self._redraw_type_chart(ty)
                )
                cb.grid(row=idx // 5, column=idx % 5, padx=4, pady=2, sticky="w")
                self._type_filters[t][tkc] = var
            ttk.Button(
                filt, text="CLEAR", command=lambda ty=t: self._clear_type_chart(ty)
            ).grid(row=0, column=5, rowspan=2, padx=(12, 4), pady=2, sticky="e")
            ttk.Button(
                filt, text="ADD POSITIONS", command=self._add_position_charts
            ).grid(row=0, column=6, rowspan=2, padx=4, pady=2, sticky="e")
            ttk.Button(
                filt, text="CLEAR ALL", command=self._clear_all_type_charts
            ).grid(row=0, column=7, rowspan=2, padx=4, pady=2, sticky="e")

            # canvas multi-lignes
            cv = tk.Canvas(tab, height=self.asset_chart_h, background="#ffffff",
                           highlightthickness=1, relief="solid")
            cv.grid(row=1, column=0, sticky="nsew", padx=8, pady=8)
            cv.bind("<Configure>", lambda e, ty=t: self._redraw_type_chart(ty))
            self._type_canvases[t] = cv

        for t in types:
            self._redraw_type_chart(t)

    def _quote_all(self):
        try:
            self.game.cmd_quote([])  # sans arg → tous les prix
        except Exception as e:
            messagebox.showerror("QUOTE", str(e))

    def _set_seed(self):
        txt = self.seed_var.get().strip()
        if not txt:
            messagebox.showinfo("SEED", "Entrez un entier dans le champ SEED.")
            return
        try:
            self.game.cmd_seed([txt])
            self._emit_ok(f"Seed set to {txt}")

            # reset equity
            s = self.game.portfolio.stats(self.game.market)
            self.equity_curve = [(self.game.market.day, s["total_value"])]
            self._redraw_chart()

            # reset des historiques d'actifs
            snap = self.game.market.snapshot()
            day = self.game.market.day
            self.asset_hist = {ticker: [(day, float(price))] for ticker, price in snap.items()}

            # (re)construire les onglets par TYPE
            self._rebuild_type_tabs()

            # Rebuild onglets/charts déjà fait juste au-dessus
            # Maintenant, rafraîchir les menus Type & Ticker
            types = sorted(self.game.market.assets.keys())
            if hasattr(self, "type_cb"):
                self.type_cb["values"] = types

            # repositionne le type + tickers
            if types:
                self.asset_type_var.set(types[0])
                # recharge la liste des tickers pour ce type
                tickers = sorted(self.game.market.assets[types[0]].keys())
                if hasattr(self, "ticker_cb"):
                    self.ticker_cb["values"] = tickers
                if tickers:
                    self.asset_ticker_var.set(tickers[0])
                    self.asset_var.set(f"{types[0]}:{tickers[0]}")
                else:
                    self.asset_ticker_var.set("")
                    self.asset_var.set("")
            else:
                if hasattr(self, "ticker_cb"):
                    self.ticker_cb["values"] = []
                self.asset_type_var.set("")
                self.asset_ticker_var.set("")
                self.asset_var.set("")


            # reset & recollect news
            self.all_news.clear()
            self._news_records_by_sig.clear()
            self._prev_active_sigs.clear()
            self._record_active_news()
            self._refresh_news_page()

            # rafraîchir les listes si elles existent
            if hasattr(self, "_assets_tvs"):   self._refresh_assets_page()
            if hasattr(self, "_pos_tv"):       self._refresh_positions_page()
            self._autosave()
        except Exception as e:
            messagebox.showerror("SEED", str(e))

    def _help(self):
        try:
            messagebox.showinfo(
                "Game help",
                "Trade from the order bar, then use NEXT to advance the market.\n\n"
                "POSITIONS shows your analytics and recent trades.\n"
                "ASSETS lists market data and total quantities.\n"
                "NEWS keeps the complete news history.\n"
                "RIVALS explains each competitor and the live ranking.\n"
                "ACHIEVEMENTS tracks your objectives.\n\n"
                "CASINO offers six optional games using fictional portfolio cash.\n\n"
                "There is no final day or fixed wealth target. Build your organization, "
                "outgrow the rival portfolios and pursue financial domination.",
                parent=self.root,
            )
        except Exception as e:
            messagebox.showerror("HELP", str(e))

    def _quit(self):
        try:
            self._autosave()
            # stoppe l'auto-next
            self._auto_running = False
            if getattr(self, "_auto_after_id", None):
                try:
                    self.root.after_cancel(self._auto_after_id)
                except Exception:
                    pass
                self._auto_after_id = None
            if hasattr(self, "_orig_print"):
                builtins.print = self._orig_print
        finally:
            self.root.destroy()

    # ---------- Mécanique GUI ----------
    def _print_to_log(self, *args, **kwargs):
        s = " ".join(str(a) for a in args)
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _toggle_news_flash(self):
        self.news_flash_enabled = not self.news_flash_enabled
        self._update_news_flash_button()
        self._autosave()

    def _update_news_flash_button(self):
        if hasattr(self, "_news_flash_btn"):
            state = "ON" if self.news_flash_enabled else "OFF"
            self._news_flash_btn.configure(text=f"NEWS FLASH: {state}")

    def _tick(self):
        # Stats
        s = self.game.portfolio.stats(self.game.market)
        
        if hasattr(self, "_progression_btn"):
            if self.game.admin_mode or self.game.market.day >= self.game.progression.DISCOVERY_DAY:
                self._progression_btn.grid()
            else:
                self._progression_btn.grid_remove()
        if hasattr(self, "_trader_btn"):
            if self.game.progression.has_capability("technical_analysis"):
                self._trader_btn.grid()
            else:
                self._trader_btn.grid_remove()
        if hasattr(self, "_progression_canvas") and self._current_page == "progression":
            self._refresh_progression_page()
            
        # positions_summary correct (qty est un int)
        pos_summary = ", ".join(
            f"{ticker}:{qty}"
            for ticker, (type_asset, qty) in self.game.portfolio.positions.items()
        ) or "none"
        short_summary = ", ".join(
            f"{ticker}:-{qty}"
            for ticker, (_type_asset, qty) in self.game.portfolio.short_positions.items()
        )
        if short_summary:
            pos_summary += f" | Shorts: {short_summary}"
        daily_pnl = s['pnl'] / s['day'] if s['day'] else 0
        daily_pnl_percentage = s['return_pct'] / s['day'] if s['day'] else 0
        self.stats_var.set(
            f"Day: {s['day']} | Cash: {s['cash']:.2f} | Value: {s['total_value']:.2f} "
            f"| PnL: {s['pnl']:.2f} ({s['return_pct']:.2f}%) |  Daily PnL : {daily_pnl:.2f} ({daily_pnl_percentage:.2f}%) | Positions: {pos_summary}"
        )
        self._refresh_order_limits()

        # Positions (texte rapide)
        if not self.game.portfolio.positions:
            self.pos_var.set("(aucune)  |  Cash: {:.2f}".format(self.game.portfolio.cash))
        else:
            lines = []
            for ticker, (type_asset, qty) in self.game.portfolio.positions.items():
                price = self.game.market.quote(type_asset, ticker)   # ✅
                lines.append(f"{type_asset}:{ticker:<8} qty:{qty:<6} price:{price:>8.2f} val:{qty*price:>10.2f}")
            lines.append(f"Cash: {self.game.portfolio.cash:.2f}")
            self.pos_var.set("   ".join(lines))

        # ✅ rafraîchir la table si elle existe
        if hasattr(self, "_pos_tv"):
            self._refresh_positions_page()
        if hasattr(self, "_achievement_notebook"):
            self.game.achievements.evaluate(self.game)
            self._refresh_achievements_page()
            newly_unlocked = self.game.achievements.drain_newly_unlocked()
            if newly_unlocked:
                self._show_achievement_popup(newly_unlocked)
        if hasattr(self, "_rivals_tv"):
            self._refresh_rivals_page()
        if hasattr(self, "_dashboard_rivals_tv"):
            self._refresh_dashboard_rivals()

        self.root.after(250, self._tick)


    # --- Auto-Next : état & helpers ---
    def _init_auto_next_state(self):
        self._auto_running = False
        self._auto_after_id = None
        self._auto_interval_ms = 1000  # 1.0s par tick initial (sera remplacé par speed_var)

    def _auto_step(self):
        """un pas d'auto-next : avance d'un jour puis se reprogramme si encore actif."""
        if not self._auto_running:
            return
        try:
            self._next()
        except Exception as e:
            self._print_to_log(f"[AUTO-NEXT arrêté] {e}")
            messagebox.showerror("Auto-Next stopped", str(e), parent=self.root)
            self._auto_running = False
            self._update_auto_widgets()
            return
        # replanifie
        self._auto_interval_ms = max(50, int(self.speed_var.get()))
        self._auto_after_id = self.root.after(self._auto_interval_ms, self._auto_step)

    def _disable_news_flash_for_fast_auto_next(self, _event=None):
        try:
            interval = int(self.speed_var.get())
        except (TypeError, ValueError, tk.TclError):
            return
        if interval > 300 or not self.news_flash_enabled:
            return
        self.news_flash_enabled = False
        self._update_news_flash_button()
        self._print_to_log(
            "News Flash automatically disabled for high-speed Auto-Next"
        )
        messagebox.showinfo(
            "News Flash disabled",
            "News Flash disabled automatically because Auto-Next speed is "
            "300 ms or faster.",
            parent=self.root,
        )
        self._autosave()

    def _toggle_auto_next(self):
        """Démarre/arrête l'auto-next"""
        if not getattr(self, "_auto_running", False):
            self._disable_news_flash_for_fast_auto_next()
        self._auto_running = not getattr(self, "_auto_running", False)
        self._update_auto_widgets()
        if self._auto_running:
            self._auto_step()
        else:
            # annule un after en cours si présent
            if self._auto_after_id is not None:
                try:
                    self.root.after_cancel(self._auto_after_id)
                except Exception:
                    pass
                self._auto_after_id = None

    def _update_auto_widgets(self):
        """Met à jour le libellé du bouton et l'état des contrôles liés"""
        if hasattr(self, "_auto_btn"):
            self._auto_btn.config(text="Stop Auto" if self._auto_running else "Auto-Next")
        # désactive Next manuel pendant l'auto pour éviter les collisions
        if hasattr(self, "_next_btn"):
            self._next_btn.config(state=(tk.DISABLED if self._auto_running else tk.NORMAL))

    # ---------- Equity chart helpers ----------
    def _push_equity_point(self):
        """Ajoute un point si on a avancé de jour; sinon met à jour le dernier point."""
        s = self.game.portfolio.stats(self.game.market)
        day, val = self.game.market.day, s["total_value"]
        if not self.equity_curve:
            self.equity_curve = [(day, val)]
        else:
            last_day, _ = self.equity_curve[-1]
            if day > last_day:
                self.equity_curve.append((day, val))
            else:
                # même jour: on met à jour la dernière valeur (ordre BUY/SELL, etc.)
                self.equity_curve[-1] = (day, val)

    def _ensure_overlay_items(self):
        """Crée (une fois) les items overlay (crosshair, marker, tooltip)."""
        if getattr(self, "_overlay_created", False):
            return
        c = self.chart
        # Crosshair vertical + horizontal
        self._ov_v = c.create_line(0, 0, 0, 0, dash=(2, 2), fill="#666", state="hidden")
        self._ov_h = c.create_line(0, 0, 0, 0, dash=(2, 2), fill="#666", state="hidden")
        # Marker (point)
        self._ov_pt = c.create_oval(0, 0, 0, 0, outline="#000", fill="#000", state="hidden")
        # Tooltip: rectangle + texte
        self._ov_box = c.create_rectangle(0, 0, 0, 0, fill="#ffffe0", outline="#999", state="hidden")
        self._ov_txt = c.create_text(0, 0, anchor="nw", text="", state="hidden")
        self._overlay_created = True

    def _on_leave(self, _evt=None):
        if not getattr(self, "_overlay_created", False):
            return
        c = self.chart
        for item in (self._ov_v, self._ov_h, self._ov_pt, self._ov_box, self._ov_txt):
            c.itemconfigure(item, state="hidden")

    def _redraw_chart(self):
        """Redessine la courbe d'équity (valo du portefeuille)."""
        c = self.chart
        c.delete("all")

        hist = self.equity_curve
        if not hist:
            self._chart_state = None
            return

        width = c.winfo_width() or c.winfo_reqwidth()
        height = self.chart_h

        # marges
        pad_left, pad_right, pad_top, pad_bottom = 40, 10, 8, 22
        x0, y0 = pad_left, pad_top
        x1, y1 = width - pad_right, height - pad_bottom
        plot_w = max(1, x1 - x0)
        plot_h = max(1, y1 - y0)

        ys = [v for _, v in hist]
        vmin, vmax = min(ys)*0.95, max(ys)*1.05
        if vmax == vmin:
            vmax += 1.0

        # labels min/max
        c.create_text(8, y1, anchor="w", text=f"{vmin:,.2f}")
        c.create_text(8, y0, anchor="w", text=f"{vmax:,.2f}")

        # grille
        for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = y1 - frac * plot_h
            c.create_line(x0, y, x1, y, dash=(2, 3))

        # points
        n = len(hist)
        pts = []
        for i, (_, v) in enumerate(hist):
            x = x0 + (plot_w * i / max(1, n - 1))
            y = y1 - (v - vmin) / (vmax - vmin) * plot_h
            pts.append((x, y))

        # polyline
        for i in range(1, len(pts)):
            xA, yA = pts[i - 1]
            xB, yB = pts[i]
            c.create_line(xA, yA, xB, yB, width=2)
        if pts:
            xL, yL = pts[-1]
            c.create_oval(xL - 3, yL - 3, xL + 3, yL + 3, fill="black")

        # axe X (jours)
        first_day, last_day = hist[0][0], hist[-1][0]
        c.create_text(x0, y1 + 12, anchor="w", text=f"Day {first_day}")
        c.create_text(x1, y1 + 12, anchor="e", text=f"Day {last_day}")

        # state pour hover
        self._chart_state = {
            "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "points": pts,
            "days": [d for d, _ in hist],
            "values": [v for _, v in hist],
        }
        self._ensure_overlay_items()
        self._on_leave()

    # ---------- Charts par TYPE ----------
    def _clear_type_chart(self, type_name: str):
        for variable in self._type_filters.get(type_name, {}).values():
            variable.set(False)
        self._redraw_type_chart(type_name)

    def _clear_all_type_charts(self):
        for filters in self._type_filters.values():
            for variable in filters.values():
                variable.set(False)
        for asset_type in self._type_canvases:
            self._redraw_type_chart(asset_type)

    def _add_position_charts(self):
        affected_types = set()
        for ticker, (asset_type, quantity) in self.game.portfolio.positions.items():
            if quantity <= 0:
                continue
            variable = self._type_filters.get(asset_type, {}).get(ticker)
            if variable is None:
                continue
            variable.set(True)
            affected_types.add(asset_type)

        for asset_type in affected_types:
            self._redraw_type_chart(asset_type)

    def _redraw_type_chart(self, type_name: str):
        c = self._type_canvases.get(type_name)
        if not c:
            return
        c.delete("all")

        # récupère les tickers visibles pour ce type
        filt = self._type_filters.get(type_name, {})
        selected = [tkc for tkc, v in filt.items() if v.get()]

        # collecte les séries (historiques) pour ce type
        # clés de self.asset_hist = "Type:Ticker"
        series = {}
        for tkc in selected:
            ticker = f"{type_name}:{tkc}"
            hist = self.asset_hist.get(ticker, [])
            if len(hist) >= 1:
                series[tkc] = hist

        if not series:
            return

        return self._draw_normalized_asset_chart(c, series)

        width = c.winfo_width() or c.winfo_reqwidth()
        height = self.asset_chart_h

        # marges
        pad_left, pad_right, pad_top, pad_bottom = 40, 10, 8, -50
        x0, y0 = pad_left, pad_top
        x1, y1 = width - pad_right, height - pad_bottom 
        plot_w = max(1, x1 - x0)
        plot_h = max(1, y1 - y0)

        # bornes Y communes (min/max sur toutes les courbes)
        all_vals = [v for hist in series.values() for _, v in hist]
        vmin, vmax = min(all_vals)*0.9, max(all_vals)*1.1
        if vmax == vmin:
            vmax += 1.0

        # labels min/max
        c.create_text(8, y1, anchor="w", text=f"{vmin:,.2f}")
        c.create_text(8, y0, anchor="w", text=f"{vmax:,.2f}")

        # grille
        for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = y1 - frac * plot_h
            c.create_line(x0, y, x1, y, dash=(2, 3))

        # palette simple (10 items)
        palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
                   "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]

        # dessine chaque courbe
        for idx, (tkc, hist) in enumerate(sorted(series.items())):
            n = len(hist)
            pts = []
            for i, (_, v) in enumerate(hist):
                x = x0 + (plot_w * i / max(1, n - 1))
                y = y1 - (v - vmin) / (vmax - vmin) * plot_h
                pts.append((x, y))
            # polyline
            for i in range(1, len(pts)):
                xA, yA = pts[i - 1]
                xB, yB = pts[i]
                c.create_line(xA, yA, xB, yB, width=2, fill=palette[idx % len(palette)])
            # dernier point
            if pts:
                xL, yL = pts[-1]
                c.create_oval(xL - 3, yL - 3, xL + 3, yL + 3,
                              fill=palette[idx % len(palette)], outline="")

        # axe X (jours) basé sur n'importe quelle série
        any_hist = next(iter(series.values()))
        first_day, last_day = any_hist[0][0], any_hist[-1][0]
        c.create_text(x0, y1 + 12, anchor="w", text=f"Day {first_day}")
        c.create_text(x1, y1 + 12, anchor="e", text=f"Day {last_day}")

        # petite légende couleur

        legend_h = 30
        lx_start = x0 - 20
        ly = y1 + legend_h  # sous la zone du graphe

        # espace horizontal entre les éléments
        step_x = 70

        for idx, tkc in enumerate(sorted(series.keys())):
            lx = lx_start + idx * step_x
            c.create_rectangle(lx, ly, lx + 10, ly + 10,
                            fill=palette[idx % len(palette)], outline="")
            c.create_text(lx + 14, ly + 5, anchor="w", text=tkc, font=("Segoe UI", 9))


    def _draw_normalized_asset_chart(self, canvas, series):
        normalized = {
            ticker: _normalize_price_history(history)
            for ticker, history in series.items()
        }
        normalized = {ticker: history for ticker, history in normalized.items() if history}
        if not normalized:
            return

        width = canvas.winfo_width()
        height = canvas.winfo_height()
        if width <= 2:
            width = canvas.winfo_reqwidth()
        if height <= 2:
            height = canvas.winfo_reqheight()

        palette = (
            "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
            "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
        )
        ordered_series = sorted(normalized.items())
        legend_column_width = 155
        legend_columns = max(1, int((width - 20) // legend_column_width))
        legend_rows = (len(ordered_series) + legend_columns - 1) // legend_columns

        pad_left, pad_right, pad_top = 58, 14, 12
        pad_bottom = 34 + legend_rows * 18
        x0, y0 = pad_left, pad_top
        x1, y1 = width - pad_right, max(pad_top + 40, height - pad_bottom)
        plot_width = max(1, x1 - x0)
        plot_height = max(1, y1 - y0)

        all_days = [day for history in normalized.values() for day, _, _ in history]
        all_changes = [change for history in normalized.values() for _, change, _ in history]
        first_day, last_day = min(all_days), max(all_days)
        raw_min, raw_max = min(min(all_changes), 0.0), max(max(all_changes), 0.0)
        span = raw_max - raw_min
        padding = max(0.25, span * 0.10)
        value_min, value_max = raw_min - padding, raw_max + padding

        def x_for(day):
            if last_day == first_day:
                return x0 + plot_width / 2
            return x0 + (day - first_day) / (last_day - first_day) * plot_width

        def y_for(value):
            return y1 - (value - value_min) / (value_max - value_min) * plot_height

        for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
            value = value_min + fraction * (value_max - value_min)
            y = y_for(value)
            canvas.create_line(x0, y, x1, y, dash=(2, 3), fill="#9aa3ad")
            canvas.create_text(
                6, y, anchor="w", text=f"{value:+.2f}%", font=("Segoe UI", 8)
            )

        zero_y = y_for(0.0)
        canvas.create_line(x0, zero_y, x1, zero_y, fill="#59636e", width=1)

        for index, (_ticker, history) in enumerate(ordered_series):
            points = [(x_for(day), y_for(change)) for day, change, _ in history]
            color = palette[index % len(palette)]
            for point_index in range(1, len(points)):
                canvas.create_line(
                    *points[point_index - 1], *points[point_index],
                    width=2, fill=color,
                )
            if points:
                x_last, y_last = points[-1]
                canvas.create_oval(
                    x_last - 3, y_last - 3, x_last + 3, y_last + 3,
                    fill=color, outline="",
                )

        canvas.create_text(x0, y1 + 14, anchor="w", text=f"Day {first_day}")
        canvas.create_text(x1, y1 + 14, anchor="e", text=f"Day {last_day}")

        legend_y = y1 + 31
        for index, (ticker, history) in enumerate(ordered_series):
            column = index % legend_columns
            row = index // legend_columns
            x = 12 + column * legend_column_width
            y = legend_y + row * 18
            color = palette[index % len(palette)]
            last_change, last_price = history[-1][1], history[-1][2]
            canvas.create_rectangle(x, y - 5, x + 10, y + 5, fill=color, outline="")
            canvas.create_text(
                x + 14,
                y,
                anchor="w",
                text=f"{ticker}  {last_price:,.2f}  {last_change:+.1f}%",
                font=("Segoe UI", 8),
            )

    def _on_resize_chart(self, _event=None):
        self._redraw_chart()

    # ---------- Pages ----------
    def _build_terminal_page(self):
        """Developer-only log page, kept away from the player dashboard."""
        page = ttk.Frame(self.container, padding=8)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        self.pages["terminal"] = page

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(header, text="Developer terminal", font=("Segoe UI", 12, "bold")).pack(side="left")
        ttk.Button(header, text="Dashboard", command=lambda: self._show("dashboard")).pack(side="right")
        ttk.Button(
            header,
            text="Clear",
            command=lambda: self._clear_terminal(),
        ).pack(side="right", padx=(0, 6))
        ttk.Button(header, text="Help output", command=self.game.help).pack(side="right", padx=(0, 6))
        ttk.Button(header, text="All prices", command=lambda: self.game.cmd_quote([])).pack(side="right", padx=(0, 6))
        ttk.Button(header, text="Last trades", command=lambda: self.game.cmd_log([])).pack(side="right", padx=(0, 6))

        frame = ttk.LabelFrame(page, text="Runtime output")
        frame.grid(row=1, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        scrollbar = ttk.Scrollbar(frame, orient="vertical")
        self.log = tk.Text(
            frame,
            wrap="word",
            yscrollcommand=scrollbar.set,
            state="disabled",
            font=("Consolas", 9),
            background="#111820",
            foreground="#d7e0ea",
            insertbackground="#ffffff",
        )
        scrollbar.config(command=self.log.yview)
        self.log.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=8)
        scrollbar.grid(row=0, column=1, sticky="ns", pady=8)

        if not hasattr(self, "_orig_print"):
            self._orig_print = builtins.print
            builtins.print = self._print_to_log
        self._print_to_log("Developer terminal ready.")

    def _clear_terminal(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _build_dashboard_page(self):
        
        self.container.rowconfigure(0, weight=1)
        self.container.columnconfigure(0, weight=1)
        
        page = ttk.Frame(self.container)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(4, weight=3)  # Charts s'étirent
        page.rowconfigure(5, weight=1)  # Log extensible
        self.pages["dashboard"] = page

        # ----- Ligne 0 : barre d'ordres -----
        order_bar = ttk.Frame(page)
        order_bar.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        order_bar.columnconfigure(12, weight=1)

        ttk.Label(order_bar, text="Type").grid(row=0, column=0, padx=(0, 6))
        ttk.Label(order_bar, text="Asset").grid(row=0, column=2, padx=(12, 6))

        # 1) Types disponibles depuis le marché
        types = sorted(self.game.market.assets.keys())  # ex: ["Bond","Commodities","ETF","Real_Estate","Stock"]
        self.type_cb = ttk.Combobox(
            order_bar, values=types, textvariable=self.asset_type_var,
            width=14, state="readonly"
        )
        self.type_cb.grid(row=0, column=1)

        # 2) Tickers dépendants du type
        def _refresh_tickers(*_):
            t = self.asset_type_var.get()
            tickers = sorted(self.game.market.assets.get(t, {}).keys())
            self.ticker_cb["values"] = tickers
            # sélection par défaut
            if tickers:
                self.asset_ticker_var.set(tickers[0])
                # maintient asset_var au format "Type:Ticker" (utilisé par _buy/_sell)
                self.asset_var.set(f"{t}:{tickers[0]}")
            else:
                self.asset_ticker_var.set("")
                self.asset_var.set("")
            if hasattr(self, "_order_availability_var"):
                self._refresh_order_limits()

        self.ticker_cb = ttk.Combobox(
            order_bar, values=[], textvariable=self.asset_ticker_var,
            width=16, state="readonly"
        )
        self.ticker_cb.grid(row=0, column=3)

        # 3) Quand on change de type, on recharge les tickers
        self.type_cb.bind("<<ComboboxSelected>>", _refresh_tickers)

        # 4) Quand on change de ticker, on recalcule asset_var
        def _on_ticker_change(*_):
            t, tk = self.asset_type_var.get(), self.asset_ticker_var.get()
            if t and tk:
                self.asset_var.set(f"{t}:{tk}")
            else:
                self.asset_var.set("")
            if hasattr(self, "_order_availability_var"):
                self._refresh_order_limits()
        self.ticker_cb.bind("<<ComboboxSelected>>", _on_ticker_change)

        # 5) Initialisation (choix du premier type)
        if types:
            self.asset_type_var.set(types[0])
            _refresh_tickers()


        ttk.Label(order_bar, text="Qty").grid(row=0, column=4, padx=(12, 6))
        self.qty_spin = ttk.Spinbox(order_bar, from_=1, to=1_000_000, textvariable=self.qty_var, width=8)
        self.qty_spin.grid(row=0, column=5)

        buy_btn = ttk.Button(order_bar, text="BUY", command=self._buy)
        sell_btn = ttk.Button(order_bar, text="SELL", command=self._sell)
        self._next_btn = ttk.Button(order_bar, text="NEXT (Advance Day)", command=self._next)
        self._auto_btn = ttk.Button(order_bar, text="Auto-Next", command=self._toggle_auto_next)

        buy_btn.grid(row=0, column=6, padx=(12, 6))
        sell_btn.grid(row=0, column=7, padx=6)
        self._next_btn.grid(row=0, column=8, padx=6)
        self._auto_btn.grid(row=0, column=9, padx=6)

        # --- Contrôle vitesse auto-next
        self.speed_var = tk.IntVar(value=1000)  # par défaut
        ttk.Label(order_bar, text="Speed (ms)").grid(row=0, column=10, padx=(12, 6))
        speed_spin = ttk.Spinbox(
            order_bar, from_=100, to=5000, increment=100,
            textvariable=self.speed_var, width=8,
            command=self._disable_news_flash_for_fast_auto_next,
        )
        speed_spin.grid(row=0, column=11)
        speed_spin.bind("<Return>", self._disable_news_flash_for_fast_auto_next)
        speed_spin.bind("<FocusOut>", self._disable_news_flash_for_fast_auto_next)

        # Espace flexible
        ttk.Label(order_bar, text="").grid(row=0, column=12, sticky="ew")

        # Bloc SEED + Quit
        ttk.Label(order_bar, text="SEED").grid(row=0, column=13, padx=(6, 6))
        seed_entry = ttk.Entry(order_bar, textvariable=self.seed_var, width=8)
        seed_entry.grid(row=0, column=14)
        seed_btn = ttk.Button(order_bar, text="Set", command=self._set_seed)
        seed_btn.grid(row=0, column=15, padx=(6, 12))

        quit_btn = ttk.Button(order_bar, text="QUIT", command=self._quit)
        quit_btn.grid(row=0, column=16)

        quick_orders = ttk.Frame(order_bar)
        quick_orders.grid(row=1, column=0, columnspan=17, sticky="ew", pady=(7, 0))
        quick_orders.columnconfigure(11, weight=1)
        self._order_availability_var = tk.StringVar(value="Available — Buy: 0   |   Sell: 0")
        ttk.Label(
            quick_orders,
            textvariable=self._order_availability_var,
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Separator(quick_orders, orient="vertical").grid(
            row=0, column=1, sticky="ns", padx=10
        )
        tk.Label(
            quick_orders, text="BUY", foreground="#1f6b3a",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=2, padx=(0, 5))
        percentages = (("25%", 0.25), ("50%", 0.50), ("MAX", 1.0))
        for offset, (label, fraction) in enumerate(percentages, start=3):
            tk.Button(
                quick_orders, text=label, width=5,
                command=lambda current_fraction=fraction: self._set_quick_order_quantity(
                    "BUY", current_fraction
                ),
                background="#dcefe3", foreground="#1f6b3a",
                activebackground="#bfe1ca", relief="flat",
                font=("Segoe UI", 8, "bold"),
            ).grid(row=0, column=offset, padx=1)
        ttk.Separator(quick_orders, orient="vertical").grid(
            row=0, column=6, sticky="ns", padx=8
        )
        tk.Label(
            quick_orders, text="SELL", foreground="#9b2c2c",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=7, padx=(0, 5))
        for offset, (label, fraction) in enumerate(percentages, start=8):
            tk.Button(
                quick_orders, text=label, width=5,
                command=lambda current_fraction=fraction: self._set_quick_order_quantity(
                    "SELL", current_fraction
                ),
                background="#f3dddd", foreground="#9b2c2c",
                activebackground="#e7bebe", relief="flat",
                font=("Segoe UI", 8, "bold"),
            ).grid(row=0, column=offset, padx=1)
        self._refresh_order_limits()

        # ----- Ligne 1 : boutons utilitaires -----
        util_bar = ttk.Frame(page)
        util_bar.grid(row=1, column=0, sticky="ew", padx=8, pady=4)
        util_bar.columnconfigure(12, weight=1)

        help_btn = ttk.Button(util_bar, text="HELP", command=self._help)
        asset_btn = ttk.Button(util_bar, text="ASSETS", command=lambda : (self._show("assets"), self._refresh_assets_page()))
        bank_btn = ttk.Button(util_bar, text="BANK", command=lambda : (self._show("bank"),self._refresh_bank_page()))
        positions_btn = ttk.Button(util_bar, text="POSITIONS", command=lambda : (self._show("positions"),self._refresh_positions_page()))
        news_btn = ttk.Button(util_bar, text="NEWS", command=lambda : (self._show("news"),self._refresh_news_page()))
        achievements_btn = ttk.Button(
            util_bar,
            text="ACHIEVEMENTS",
            command=lambda: (self._show("achievements"), self._refresh_achievements_page()),
        )
        rivals_btn = ttk.Button(
            util_bar,
            text="RIVALS",
            command=lambda: (self._show("rivals"), self._refresh_rivals_page(force=True)),
        )
        casino_btn = ttk.Button(
            util_bar,
            text="CASINO",
            command=lambda: (self._show("casino"), self._refresh_casino_page()),
        )
        recovery_btn = ttk.Button(
            util_bar,
            text="ARCADE",
            command=lambda: (self._show("recovery"), self._refresh_recovery_page()),
        )
        self._progression_btn = ttk.Button(
            util_bar,
            text="PROGRESSION",
            command=lambda: (self._show("progression"), self._refresh_progression_page()),
        )
        self._trader_btn = ttk.Button(
            util_bar, text="TRADER DESK",
            command=lambda: (self._show("trader"), self._refresh_trader_page()),
        )
        terminal_btn = ttk.Button(
            util_bar,
            text="TERMINAL",
            command=lambda: self._show("terminal"),
        )
        self._news_flash_btn = ttk.Button(
            util_bar,
            command=self._toggle_news_flash,
        )
        
        # Boutons
        for column, widget in enumerate((
            positions_btn, asset_btn, bank_btn, news_btn,
            achievements_btn, rivals_btn, casino_btn, recovery_btn, self._progression_btn,
            self._trader_btn, terminal_btn, help_btn,
        )):
            widget.grid(row=0, column=column, padx=3)
        self._news_flash_btn.grid(row=0, column=12, padx=3)
        self._update_news_flash_button()
        if not self.game.admin_mode and self.game.market.day < self.game.progression.DISCOVERY_DAY:
            self._progression_btn.grid_remove()
        if not self.game.progression.has_capability("technical_analysis"):
            self._trader_btn.grid_remove()
        
        # ----- Ligne 2 : Stats -----
        stats_frame = ttk.LabelFrame(page, text="Stats")
        stats_frame.grid(row=2, column=0, sticky="ew", padx=8, pady=4)
        stats_frame.columnconfigure(0, weight=1)
        ttk.Label(stats_frame, textvariable=self.stats_var, anchor="w").grid(row=0, column=0, sticky="ew", padx=8, pady=6)

        # ----- Ligne 3 : Charts (2 colonnes) -----
        charts_row = ttk.Frame(page)
        charts_row.grid(row=4, column=0, sticky="nsew", padx=8, pady=4)
        charts_row.columnconfigure(0, weight=1)
        charts_row.columnconfigure(1, weight=1)
        charts_row.rowconfigure(0, weight=1)

        # Colonne gauche : Portfolio Value
        chart_frame = ttk.LabelFrame(charts_row, text="Portfolio Value")
        chart_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        chart_frame.columnconfigure(0, weight=1)
        chart_frame.rowconfigure(0, weight=1)  # canvas grandit en hauteur

        self.chart_h = 400
        self.chart = tk.Canvas(
            chart_frame, height=self.chart_h, background="#ffffff",
            highlightthickness=1, relief="solid"
        )
        self.chart.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.chart.bind("<Configure>", self._on_resize_chart)
        self.chart.bind("<Leave>", self._on_leave)     # sortir du canvas

        # Colonne droite : Asset Prices (Notebook par TYPE)
        assets_frame = ttk.LabelFrame(charts_row, text="Asset Prices")
        assets_frame.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        assets_frame.columnconfigure(0, weight=1)
        assets_frame.rowconfigure(0, weight=1)

        # Historique d'actifs (init si besoin)
        if not self.asset_hist:
            snap0 = self.game.market.snapshot()
            self.asset_hist = {ticker: [(self.game.market.day, float(price))] for ticker, price in snap0.items()}

        self.type_tabs = ttk.Notebook(assets_frame)
        self.type_tabs.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)

        self.asset_chart_h = 160
        # registres par TYPE
        self._type_canvases = {}       # type -> Canvas
        self._type_filters = {}        # type -> {ticker: tk.BooleanVar}

        # liste des TYPES depuis le marché
        types = list(self.game.market.assets.keys())
        for t in types:
            tab = ttk.Frame(self.type_tabs)
            tab.columnconfigure(0, weight=1)
            tab.rowconfigure(1, weight=1)  # la rangée du canvas s'étire
            self.type_tabs.add(tab, text=t)

            # ligne de filtres (checkbox par ticker)
            filt = ttk.Frame(tab)
            filt.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 0))
            self._type_filters[t] = {}
            tickers = sorted(self.game.market.assets[t].keys())
            # 2 rangées * 5 colonnes pour 10 tickers
            for idx, tkc in enumerate(tickers):
                var = tk.BooleanVar(value=False)
                cb = ttk.Checkbutton(
                    filt, text=tkc, variable=var,
                    command=lambda ty=t: self._redraw_type_chart(ty)
                )
                cb.grid(row=idx // 5, column=idx % 5, padx=4, pady=2, sticky="w")
                self._type_filters[t][tkc] = var
            ttk.Button(
                filt, text="CLEAR", command=lambda ty=t: self._clear_type_chart(ty)
            ).grid(row=0, column=5, rowspan=2, padx=(12, 4), pady=2, sticky="e")
            ttk.Button(
                filt, text="ADD POSITIONS", command=self._add_position_charts
            ).grid(row=0, column=6, rowspan=2, padx=4, pady=2, sticky="e")
            ttk.Button(
                filt, text="CLEAR ALL", command=self._clear_all_type_charts
            ).grid(row=0, column=7, rowspan=2, padx=4, pady=2, sticky="e")

            # canvas multi-lignes
            self.asset_chart_h = 200  # hauteur de départ un peu plus grande
            cv = tk.Canvas(tab, height=self.asset_chart_h, background="#ffffff",
                           highlightthickness=1, relief="solid")
            cv.grid(row=1, column=0, sticky="nsew", padx=8, pady=8)
            self._type_canvases[t] = cv

            # redessine quand le canvas est redimensionné
            cv.bind("<Configure>", lambda e, ty=t: self._redraw_type_chart(ty))

        # premier dessin
        for t in types:
            self._redraw_type_chart(t)

        # ----- Ligne 5 : classement compact -----
        self._build_dashboard_rivals(page)

        # Historique d'équity (valo)
        if not self.equity_curve:
            s0 = self.game.portfolio.stats(self.game.market)
            self.equity_curve = [(self.game.market.day, s0["total_value"])]
        self._redraw_chart()

    def _build_dashboard_rivals(self, page):
        frame = ttk.LabelFrame(page, text="Live rivals ranking")
        frame.grid(row=5, column=0, sticky="nsew", padx=8, pady=(4, 8))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        columns = ("rank", "name", "value", "return", "gap", "today")
        self._dashboard_rivals_tv = ttk.Treeview(
            frame, columns=columns, show="headings", height=4, selectmode="none"
        )
        for column, title, width in (
            ("rank", "Rank", 55),
            ("name", "Competitor", 180),
            ("value", "Portfolio value", 150),
            ("return", "Return", 100),
            ("gap", "Gap vs you", 140),
            ("today", "Trades today", 100),
        ):
            self._dashboard_rivals_tv.heading(column, text=title)
            self._dashboard_rivals_tv.column(column, width=width, anchor="center")
        self._dashboard_rivals_tv.tag_configure("player", foreground="#237a3b")
        self._dashboard_rivals_tv.tag_configure("leader", background="#eef4fb")
        self._dashboard_rivals_tv.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self._last_dashboard_rivals_signature = None
        self._refresh_dashboard_rivals(force=True)

    def _refresh_dashboard_rivals(self, force=False):
        rows = self.game.opponents.leaderboard(
            self.game.market, self.game.portfolio, self.game.player_name
        )
        player_value = next(row["value"] for row in rows if row["id"] == "player")
        signature = tuple(
            (
                row["id"], row["rank"], round(row["value"], 2),
                round(row["return_pct"], 2), row["actions_today"],
            )
            for row in rows
        )
        if not force and signature == self._last_dashboard_rivals_signature:
            return
        self._last_dashboard_rivals_signature = signature
        tree = self._dashboard_rivals_tv
        tree.delete(*tree.get_children())
        for row in rows:
            gap = row["value"] - player_value
            tags = tuple(
                tag for tag, enabled in (
                    ("player", row["id"] == "player"),
                    ("leader", row["rank"] == 1),
                ) if enabled
            )
            tree.insert(
                "",
                "end",
                values=(
                    f"#{row['rank']}", row["name"], f"${row['value']:,.2f}",
                    f"{row['return_pct']:+.2f}%", f"${gap:+,.2f}",
                    "—" if row["id"] == "player" else f"{row['actions_today']} / 3",
                ),
                tags=tags,
            )

    def _build_menu_page(self):
        page = ttk.Frame(self.container)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        self.pages["menu"] = page

        # --- Image de fond ---
        background_path = DEFAULT_PATHS.asset_dir / "background_menu_rivals.png"
        self._bg_img_orig = Image.open(background_path)         # garde l’originale
        self._background_photo = None

        self.canvas_bg = tk.Canvas(page, highlightthickness=0, borderwidth=0)
        self.canvas_bg.grid(row=0, column=0, rowspan=3, columnspan=3, sticky="nsew")

        # le container doit pouvoir s’étirer
        page.grid_rowconfigure(0, weight=1)
        page.grid_columnconfigure(0, weight=1)

        def _redraw_bg(event=None):
            if self._bg_img_orig is None:
                return
            cw, ch = self.canvas_bg.winfo_width(), self.canvas_bg.winfo_height()
            if cw <= 1 or ch <= 1:
                return
            iw, ih = self._bg_img_orig.size

            # --- mode 'cover': on remplit toute la zone (quitte à rogner) ---
            scale = max(cw / iw, ch / ih)
            nw, nh = int(iw * scale), int(ih * scale)

            img = self._bg_img_orig.resize((nw, nh), Image.LANCZOS)
            self._background_photo = ImageTk.PhotoImage(img)    # garder une réf pour éviter GC

            self.canvas_bg.delete("bg")
            # centre l’image, plus de bande blanche
            self.canvas_bg.create_image(cw // 2, ch // 2, image=self._background_photo,
                                        anchor="center", tags="bg")

        # redessine quand la fenêtre/canvas est redimensionné
        self.canvas_bg.bind("<Configure>", _redraw_bg)
        _redraw_bg()


        btns = ttk.Frame(page)
        btns.place(relx=0.5, rely=0.5, anchor="center")
        btns.grid_columnconfigure(0, weight=1)
        btns.grid_columnconfigure(1, weight=1)

        # ---------- Variables ----------
        self.start_cash_var = tk.StringVar(value=str(int(DEFAULT_START_CASH)))
        self.player_name_var = tk.StringVar(value=self.game.player_name)

        # ---------- Helpers ----------
        def _update_button(cash_str: str):
            def ok_int(s, lo, hi):
                return s.isdigit() and lo <= int(s) <= hi
            ok = ok_int(cash_str, 0, 1_000_000)
            if hasattr(self, "_open_btn"):
                self._open_btn.config(state=("normal" if ok else "disabled"))

        # validateur CASH (utilise %P = valeur proposée)
        def _validate_cash(P: str) -> bool:
            if P == "":
                if hasattr(self, "_open_btn"):
                    self._open_btn.config(state="disabled")
                return True
            if not P.isdigit():
                if hasattr(self, "_open_btn"):
                    self._open_btn.config(state="disabled")
                return False
            if int(P) > 1_000_000:
                return False
            _update_button(P)
            return True

        vcmd_cash = (btns.register(_validate_cash), "%P")

        # ---------- Widgets ----------
        ttk.Label(btns, text="Player name").grid(row=0, column=0, padx=6, pady=6, sticky="e")
        ttk.Entry(btns, textvariable=self.player_name_var, width=12).grid(
            row=0, column=1, padx=6, pady=6, sticky="w"
        )
        ttk.Label(btns, text="Starting cash").grid(row=1, column=0, padx=6, pady=6, sticky="e")
        ttk.Entry(btns, textvariable=self.start_cash_var, width=12,
                validate="key", validatecommand=vcmd_cash).grid(row=1, column=1, padx=6, pady=6, sticky="w")

        # Bouton 
        self._open_btn = ttk.Button(
            btns, text="NEW GAME", width=24,
            command=lambda: self._open_save_slot_dialog("new"),
            state="normal"
        )
        self._open_btn.grid(row=2, column=0, columnspan=2, padx=6, pady=6)

        self._continue_btn = ttk.Button(
            btns, text="CONTINUE GAME", width=24,
            command=self._resume_game,
            state=("normal" if self._has_any_save_slot() else "disabled"),
        )
        self._continue_btn.grid(row=3, column=0, columnspan=2, padx=6, pady=(0, 6))

        if self._save_slot_migration_error:
            self.root.after_idle(
                lambda: messagebox.showwarning(
                    "Save-slot initialization problem",
                    "The save-slot system could not finish its initialization:\n"
                    f"{self._save_slot_migration_error}",
                    parent=self.root,
                )
            )

        # responsive
        page.bind("<Configure>", lambda e: self.canvas_bg.config(width=e.width, height=e.height))

    @staticmethod
    def _format_save_slot_time(value):
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone().strftime(
                "%d %b %Y · %H:%M"
            )
        except (TypeError, ValueError):
            return "Unknown date"

    def _open_save_slot_dialog(self, mode):
        previous = getattr(self, "_save_slot_window", None)
        if previous is not None:
            try:
                if previous.winfo_exists():
                    previous.destroy()
            except Exception:
                pass

        popup = tk.Toplevel(self.root)
        self._save_slot_window = popup
        popup.title("Choose a save slot")
        popup.transient(self.root)
        popup.resizable(False, False)
        popup.configure(background="#10251f")
        popup.grab_set()

        title = "START A NEW GAME" if mode == "new" else "CONTINUE A GAME"
        subtitle = (
            "Choose an empty slot or replace an existing saved game."
            if mode == "new"
            else "Choose one of your saved games."
        )
        tk.Label(
            popup, text=title, background="#10251f", foreground="#e2b857",
            font=("Segoe UI", 16, "bold"),
        ).pack(padx=22, pady=(18, 2))
        tk.Label(
            popup, text=subtitle, background="#10251f", foreground="#c5d4cf",
            font=("Segoe UI", 9),
        ).pack(padx=22, pady=(0, 12))

        slots = tk.Frame(popup, background="#10251f")
        slots.pack(fill="both", expand=True, padx=18)
        for slot, repository in self._save_slots.items():
            card = tk.Frame(
                slots, background="#17372e", highlightbackground="#426659",
                highlightthickness=1, padx=12, pady=10,
            )
            card.pack(fill="x", pady=5)
            card.columnconfigure(1, weight=1)
            tk.Label(
                card, text=f"SLOT {slot}", width=9, anchor="w",
                background="#17372e", foreground="#e2b857",
                font=("Segoe UI", 11, "bold"),
            ).grid(row=0, column=0, rowspan=2, sticky="w")

            summary = None
            error = ""
            if repository.exists():
                try:
                    summary = repository.summary()
                except SaveGameError as exc:
                    error = str(exc)
            if summary:
                tk.Label(
                    card,
                    text=(
                        f"{summary['player_name']}  ·  Day {summary['day']}  ·  "
                        f"Portfolio ${summary['total_value']:,.2f}"
                    ),
                    anchor="w", background="#17372e", foreground="white",
                    font=("Segoe UI", 10, "bold"),
                ).grid(row=0, column=1, sticky="w", padx=8)
                tk.Label(
                    card,
                    text=f"Saved {self._format_save_slot_time(summary['saved_at'])}",
                    anchor="w", background="#17372e", foreground="#9fb9b0",
                ).grid(row=1, column=1, sticky="w", padx=8)
            elif error:
                tk.Label(
                    card, text="UNREADABLE SAVED GAME", anchor="w",
                    background="#17372e", foreground="#ef8f8f",
                    font=("Segoe UI", 10, "bold"),
                ).grid(row=0, column=1, sticky="w", padx=8)
                tk.Label(
                    card, text=error, anchor="w", background="#17372e",
                    foreground="#c5d4cf", wraplength=400,
                ).grid(row=1, column=1, sticky="w", padx=8)
            else:
                tk.Label(
                    card, text="EMPTY SLOT", anchor="w", background="#17372e",
                    foreground="#9fb9b0", font=("Segoe UI", 10, "bold"),
                ).grid(row=0, column=1, rowspan=2, sticky="w", padx=8)

            actions = tk.Frame(card, background="#17372e")
            actions.grid(row=0, column=2, rowspan=2, sticky="e", padx=(12, 0))
            if mode == "new":
                action_text = "REPLACE" if repository.exists() else "USE SLOT"
                tk.Button(
                    actions, text=action_text,
                    command=lambda selected=slot, owner=popup:
                        self._start_new_game_in_slot(selected, owner),
                    background="#c29334", foreground="#10231d", relief="flat",
                    font=("Segoe UI", 9, "bold"), width=10,
                ).pack(side="left", padx=3)
            else:
                tk.Button(
                    actions, text="CONTINUE",
                    command=lambda selected=slot, owner=popup:
                        self._continue_save_slot(selected, owner),
                    state="normal" if summary else "disabled",
                    background="#c29334", foreground="#10231d", relief="flat",
                    font=("Segoe UI", 9, "bold"), width=10,
                ).pack(side="left", padx=3)
            if repository.exists():
                tk.Button(
                    actions, text="DELETE",
                    command=lambda selected=slot, current_mode=mode, owner=popup:
                        self._delete_save_slot(selected, current_mode, owner),
                    background="#6d3438", foreground="white", relief="flat", width=8,
                ).pack(side="left", padx=3)

        ttk.Button(popup, text="CANCEL", command=popup.destroy).pack(pady=(12, 16))
        popup.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - popup.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - popup.winfo_height()) // 2
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _start_new_game_in_slot(self, slot, popup):
        repository = self._save_slots[slot]
        if repository.exists() and not messagebox.askyesno(
            "Replace saved game",
            f"Slot {slot} already contains a saved game.\n\n"
            "Replace it with a new game? This cannot be undone.",
            parent=popup,
        ):
            return
        try:
            self._activate_save_slot(slot)
            popup.destroy()
            self._apply_start_params()
            self._refresh_menu_save_buttons()
            self._show("dashboard")
            self.root.after(50, self._prompt_tutorial)
        except Exception as exc:
            messagebox.showerror("New game", str(exc), parent=self.root)

    def _continue_save_slot(self, slot, popup):
        try:
            summary = self._save_slots[slot].summary()
        except Exception as exc:
            messagebox.showerror("Continue", str(exc), parent=popup)
            return
        if _admin_save_requires_code(summary.get("player_name")):
            access_code = simpledialog.askstring(
                "Admin save",
                "Enter the admin access code to continue this saved game.\n"
                "Set your local code in data/admin_code.local before continuing.",
                parent=popup,
                show="*",
            )
            if not _admin_save_code_is_valid(access_code):
                popup.destroy()
                self._show("menu")
                if access_code is not None:
                    messagebox.showerror(
                        "Admin save locked",
                        "Incorrect admin access code.",
                        parent=self.root,
                    )
                return
        popup.destroy()
        self._resume_game(slot)

    def _delete_save_slot(self, slot, mode, popup):
        if not messagebox.askyesno(
            "Delete saved game",
            f"Delete the saved game in Slot {slot}?\n\nThis cannot be undone.",
            parent=popup,
        ):
            return
        try:
            self._save_slots[slot].delete()
            if self._active_save_slot == slot:
                self._active_save_slot = None
                self.game.save_store = None
                self._session_started = False
            popup.destroy()
            self._refresh_menu_save_buttons()
            self._open_save_slot_dialog(mode)
        except Exception as exc:
            messagebox.showerror("Delete saved game", str(exc), parent=popup)

    def _apply_start_params(self):
        try:
            cash = float(self.start_cash_var.get())
        except Exception:
            cash = 0.0

        # L'identité détermine le mode test avant la remise à zéro de la partie.
        self.game.set_player_name(self.player_name_var.get())
        # Le joueur et chaque rival partent exactement avec le même capital.
        self.game.reset_game(cash)
        self._session_started = True

        # 3) sème la courbe d’équity AU NIVEAU saisi
        day0 = self.game.market.day
        self.equity_curve = [(day0, self.game.portfolio.value(self.game.market))]
        self._refresh_rivals_page(force=True)
        self._autosave()


    def _build_assets_page(self):
        page = ttk.Frame(self.container, padding=8)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        self.pages["assets"] = page

        # Header
        hdr = ttk.Frame(page)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        hdr.columnconfigure(1, weight=1)  # espace flexible

        ttk.Label(hdr, text="Assets — Prices by Type", font=("Segoe UI", 12, "bold")).grid(row=0, column=0, sticky="w")

        self._costs_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self._costs_var, foreground="#444").grid(row=0, column=1, sticky="e", padx=(8, 12))

        btns = ttk.Frame(hdr)
        btns.grid(row=0, column=2, sticky="e")
        ttk.Button(btns, text="Refresh", command=self._refresh_assets_page).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Dashboard", command=lambda: self._show("dashboard")).pack(side="left")

        filters = ttk.Frame(page)
        filters.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self._asset_search_var = tk.StringVar()
        self._asset_type_filter_var = tk.StringVar(value="All")
        self._asset_sort_var = tk.StringVar(value="Name")
        self._asset_sort_direction_var = tk.StringVar(value="Ascending")
        self._asset_results_var = tk.StringVar(value="0 assets")

        ttk.Label(filters, text="Search").pack(side="left")
        ttk.Entry(filters, textvariable=self._asset_search_var, width=18).pack(
            side="left", padx=(4, 10)
        )
        ttk.Label(filters, text="Type").pack(side="left")
        ttk.Combobox(
            filters,
            textvariable=self._asset_type_filter_var,
            values=("All", *self.game.market.assets.keys()),
            state="readonly",
            width=13,
        ).pack(side="left", padx=(4, 10))
        ttk.Button(filters, text="Reset", command=self._reset_asset_filters).pack(
            side="left", padx=(2, 0)
        )
        ttk.Label(
            filters, textvariable=self._asset_results_var, font=("Segoe UI", 9, "bold")
        ).pack(side="right")

        # Corps avec grilles (2 colonnes pour mieux remplir l'espace)
        body = ttk.Frame(page)
        body.grid(row=2, column=0, sticky="nsew")
        self._asset_body = body
        for c in (0, 1):
            body.columnconfigure(c, weight=1)

        # 1) Prépare un dict {type: Treeview}
        self._assets_tvs = {}
        self._asset_frames = {}
        self._asset_frame_layout = {}

        # 2) Liste des types depuis le marché (garantie au démarrage)
        types = list(self.game.market.assets.keys())  # ex: Stock, Bond, Real_Estate, ETF, Commodities
        for row in range((len(types) + 1) // 2):
            body.rowconfigure(row, weight=1)

        # 3) Construit un LabelFrame + Treeview par type
        for idx, t in enumerate(types):
            r, c = divmod(idx, 2)  # 2 colonnes
            lf = _RoundedCard(body, radius=12, padding=7)
            lf.grid(
                row=r,
                column=c,
                sticky="nsew",
                padx=(0, 6) if c == 0 else (6, 0),
                pady=(0, 6),
            )
            content = lf.content
            content.columnconfigure(0, weight=1)
            content.rowconfigure(0, weight=1)

            cols = ("name", "ticker", "price", "drift", "vol", "volume", "total_units")
            style = ttk.Style(self.root)
            style.configure("Assets.Treeview", rowheight=19, borderwidth=0, relief="flat")
            tv = ttk.Treeview(
                content, columns=cols, show="headings", height=10, style="Assets.Treeview"
            )
            spec = [
                ("name", t, 125, "center"),
                ("ticker", "Ticker", 50, "center"),
                ("price", "Price", 60, "center"),
                ("drift", "Trend", 55, "center"),
                ("vol", "Volatility", 60, "center"),
                ("volume", "Daily volume", 75, "center"),
                ("total_units", "Total qty | Supply idx", 120, "center"),
            ]
            for col, text, w, anc in spec:
                tv.heading(
                    col,
                    text=text,
                    anchor="center",
                    command=lambda current=col: self._sort_assets_by(current),
                )
                tv.column(col, width=w, minwidth=min(50, w), anchor=anc, stretch=True)
            tv.grid(row=0, column=0, sticky="nsew")
            tv.bind(
                "<Double-1>",
                lambda event, asset_type=t: self._select_asset_from_table(asset_type, event),
            )

            self._assets_tvs[t] = tv
            self._asset_frames[t] = lf
            self._asset_frame_layout[t] = (r, c)

        for variable in (
            self._asset_search_var,
            self._asset_type_filter_var,
            self._asset_sort_var,
            self._asset_sort_direction_var,
        ):
            variable.trace_add("write", lambda *_args: self._refresh_assets_page())

        # 4) Première population
        self._refresh_assets_page()

    def _refresh_assets_page(self):
        # Pour chaque type, on efface puis on remplit avec les objets Asset du marché
        m = self.game.market
        # Si jamais le marché a changé (seed/next), on synchronise la liste des tables
        pf = self.game.portfolio
        self._costs_var.set(f"Fees: {pf.fee_rate*100:.2f}% | Slippage base: {pf.slippage_base_bps:.1f} bps")
        if set(self._assets_tvs.keys()) != set(m.assets.keys()):
            self._build_assets_page()
            return

        selected_type = self._asset_type_filter_var.get()
        for row in range((len(self._assets_tvs) + 1) // 2):
            self._asset_body.rowconfigure(
                row, weight=1 if selected_type == "All" or row == 0 else 0
            )
        total_visible = 0
        for t, tv in self._assets_tvs.items():
            frame = self._asset_frames[t]
            row, column = self._asset_frame_layout[t]
            if selected_type != "All" and t != selected_type:
                frame.grid_remove()
                continue
            if selected_type == "All":
                frame.grid(
                    row=row,
                    column=column,
                    columnspan=1,
                    sticky="nsew",
                    padx=(0, 6) if column == 0 else (6, 0),
                    pady=(0, 6),
                )
            else:
                frame.grid(
                    row=0, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 6)
                )
            tv.delete(*tv.get_children())
            d = m.assets.get(t, {})  # Dict[ticker] -> Asset
            rows = [asset for asset in d.values() if self._asset_matches_filters(asset)]
            rows = self._sorted_assets(rows)
            total_visible += len(rows)
            for a in rows:
                tv.insert("", "end", iid=a.ticker, values=(
                    a.name,
                    a.ticker,
                    f"{a.price} $",
                    f"{_annualized_trend_percent(a.drift):.2f} %",
                    f"{_annualized_volatility_percent(a.vol):.2f} %",
                    _format_large_quantity(a.volume),
                    _format_supply_quantity(a),
                ))
        self._asset_results_var.set(
            f"{total_visible} asset{'s' if total_visible != 1 else ''}"
        )
        self._update_asset_headings()

    def _asset_matches_filters(self, asset):
        search = self._asset_search_var.get().strip().lower()
        if search and search not in asset.name.lower() and search not in asset.ticker.lower():
            return False
        return True

    def _sorted_assets(self, assets):
        sort_name = self._asset_sort_var.get()
        field = {
            "Name": "name",
            "Ticker": "ticker",
            "Price": "price",
            "Trend": "drift",
            "Volatility": "vol",
            "Daily volume": "volume",
            "Total quantity": "total_units",
        }[sort_name]
        reverse = self._asset_sort_direction_var.get() == "Descending"
        present, missing = [], []
        for asset in assets:
            value = getattr(asset, field)
            if value is None:
                missing.append(asset)
            else:
                normalized = value.lower() if isinstance(value, str) else float(value)
                present.append((normalized, asset.name.lower(), asset))
        present.sort(key=lambda item: (item[0], item[1]), reverse=reverse)
        return [item[2] for item in present] + sorted(missing, key=lambda asset: asset.name.lower())

    def _sort_assets_by(self, column):
        sort_name = {
            "name": "Name",
            "ticker": "Ticker",
            "price": "Price",
            "drift": "Trend",
            "vol": "Volatility",
            "volume": "Daily volume",
            "total_units": "Total quantity",
        }[column]
        if self._asset_sort_var.get() == sort_name:
            direction = (
                "Descending"
                if self._asset_sort_direction_var.get() == "Ascending"
                else "Ascending"
            )
            self._asset_sort_direction_var.set(direction)
        else:
            self._asset_sort_var.set(sort_name)
            self._asset_sort_direction_var.set(
                "Ascending" if sort_name in {"Name", "Ticker"} else "Descending"
            )

    def _update_asset_headings(self):
        labels = {
            "ticker": "Ticker", "price": "Price", "drift": "Trend",
            "vol": "Volatility", "volume": "Daily volume",
            "total_units": "Total qty | Supply idx",
        }
        selected = self._asset_sort_var.get()
        arrow = " ▲" if self._asset_sort_direction_var.get() == "Ascending" else " ▼"
        for asset_type, tree in self._assets_tvs.items():
            name_label = asset_type
            tree.heading("name", text=name_label + (arrow if selected == "Name" else ""))
            for column, label in labels.items():
                selected_column = (
                    selected == "Total quantity"
                    if column == "total_units" else label == selected
                )
                tree.heading(column, text=label + (arrow if selected_column else ""))

    def _reset_asset_filters(self):
        self._asset_search_var.set("")
        self._asset_type_filter_var.set("All")
        self._asset_sort_var.set("Name")
        self._asset_sort_direction_var.set("Ascending")

    def _select_asset_from_table(self, asset_type, event):
        tree = self._assets_tvs[asset_type]
        item_id = tree.identify_row(event.y)
        if not item_id:
            return
        ticker = tree.item(item_id, "values")[1]
        self._select_dashboard_asset(asset_type, ticker)

    def _select_position_from_table(self, event):
        item_id = self._pos_tv.identify_row(event.y)
        if not item_id:
            return
        asset_ref = str(self._pos_tv.item(item_id, "values")[0])
        asset_type, separator, ticker = asset_ref.partition(":")
        if separator and ticker in self.game.market.assets.get(asset_type, {}):
            self._select_dashboard_asset(asset_type, ticker)

    def _select_dashboard_asset(self, asset_type, ticker):
        self.asset_type_var.set(asset_type)
        self.type_cb["values"] = sorted(self.game.market.assets.keys())
        tickers = sorted(self.game.market.assets[asset_type].keys())
        self.ticker_cb["values"] = tickers
        self.asset_ticker_var.set(ticker)
        self.asset_var.set(f"{asset_type}:{ticker}")
        if asset_type in self._type_filters and ticker in self._type_filters[asset_type]:
            self._type_filters[asset_type][ticker].set(True)
            type_index = list(self.game.market.assets.keys()).index(asset_type)
            self.type_tabs.select(type_index)
            self._redraw_type_chart(asset_type)
        self._refresh_order_limits()
        self._show("dashboard")

    def _build_news_page(self):
        page = ttk.Frame(self.container, padding=8)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        self.pages["news"] = page

        # Header
        hdr = ttk.Frame(page)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(hdr, text="News", font=("Segoe UI", 12, "bold")).pack(side="left")
        ttk.Button(hdr, text="Dashboard", command=lambda: self._show("dashboard")).pack(side="right", padx=4)
        ttk.Button(hdr, text="Refresh", command=self._refresh_news_page).pack(side="right")

        # The page starts with a 30/70 vertical split. The sash remains draggable.
        news_panes = ttk.Panedwindow(page, orient="vertical")
        news_panes.grid(row=1, column=0, sticky="nsew")
        self._news_panes = news_panes

        # Upper 30%: the two compact news tables.
        body = ttk.Frame(news_panes)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        news_panes.add(body, weight=3)

        # ---- Active News (avec Days left)
        lf_active = ttk.LabelFrame(body, text="Active news")
        lf_active.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        cols_a = ("title", "sym", "drift", "vol", "days_left")
        tv_a = ttk.Treeview(lf_active, columns=cols_a, show="headings", height=6)
        tv_a.heading("title", text="Title");      tv_a.column("title", anchor="w", stretch=True, width=320, minwidth=150)
        tv_a.heading("sym", text="Ticker");       tv_a.column("sym", anchor="center", stretch=True, width=160, minwidth=100)
        tv_a.heading("drift", text="Trend (pp)"); tv_a.column("drift", anchor="center", stretch=True, width=80, minwidth=70)
        tv_a.heading("vol", text="Volatility ×");        tv_a.column("vol", anchor="center", stretch=True, width=80, minwidth=70)
        tv_a.heading("days_left", text="Days");   tv_a.column("days_left", anchor="center", stretch=True, width=80, minwidth=70)
        tv_a.pack(fill="both", expand=True)
        tv_a.bind(
            "<Double-1>",
            lambda event, tree=tv_a: self._select_news_asset(tree, event),
        )
        self._news_tv_active = tv_a

        # ---- All News (sans Days Left / Status)
        lf_all = ttk.LabelFrame(body, text="All news (since start)")
        lf_all.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        cols_b = ("title", "sym", "drift", "vol", "start", "end")
        tv_b = ttk.Treeview(lf_all, columns=cols_b, show="headings", height=6)
        tv_b.heading("title", text="Title");      tv_b.column("title", width=260, anchor="center")
        tv_b.heading("sym",   text="Ticker");     tv_b.column("sym",   width=100, anchor="center")
        tv_b.heading("drift", text="Trend");      tv_b.column("drift", width=70, anchor="e")
        tv_b.heading("vol",   text="Volatility ×");      tv_b.column("vol",   width=70, anchor="e")
        tv_b.heading("start", text="Start day");  tv_b.column("start", width=70, anchor="center")
        tv_b.heading("end",   text="End day");    tv_b.column("end",   width=70, anchor="center")
        tv_b.pack(fill="both", expand=True)
        tv_b.bind(
            "<Double-1>",
            lambda event, tree=tv_b: self._select_news_asset(tree, event),
        )
        self._news_tv_all = tv_b

        # Lower 70%: the journalist tools live directly on the News page.
        newsroom = ttk.LabelFrame(news_panes, text="Journalist newsroom")
        news_panes.add(newsroom, weight=7)
        self._build_journalism_newsroom(newsroom)

        def set_initial_news_split(event):
            if getattr(self, "_news_split_initialized", False) or event.height < 300:
                return
            self._news_split_initialized = True
            news_panes.sashpos(0, int(event.height * .30))

        news_panes.bind("<Configure>", set_initial_news_split)

        self._refresh_news_page()

    def _select_news_asset(self, tree, event):
        item_id = tree.identify_row(event.y)
        if not item_id:
            return
        values = tree.item(item_id, "values")
        if len(values) < 2:
            return
        asset_type, separator, ticker = str(values[1]).partition(":")
        if separator and ticker in self.game.market.assets.get(asset_type, {}):
            self._select_dashboard_asset(asset_type, ticker)

    def _refresh_news_page(self):
        exact = self.game.progression.has_capability("news_analysis")
        # Active
        if hasattr(self, "_news_tv_active"):
            tv = self._news_tv_active
            tv.heading("drift", text="Trend (pp)" if exact else "Direction")
            tv.heading("vol", text="Volatility ×" if exact else "Volatility")
            tv.heading("days_left", text="Days" if exact else "Status")
            tv.delete(*tv.get_children())
            for n in getattr(self.game.market, "active_news", []):
                if getattr(n, "is_secondary", False) and not self.game.progression.has_capability("sector_intelligence"):
                    continue
                direction = "Positive" if n.drift_shift > 0 else "Negative" if n.drift_shift < 0 else "Uncertain"
                tv.insert("", "end", values=(
                    f"{getattr(n, 'title', '')}",
                    f"{n.type_asset}:{n.ticker}",
                    f"{float(n.drift_shift)*100:.3f}" if exact else direction,
                    f"{float(n.vol_mult):.2f}" if exact else "Hidden",
                    int(getattr(n, "days_remaining", 0)) if exact else "Active",
                ))

        # All
        if hasattr(self, "_news_tv_all"):
            tv = self._news_tv_all
            tv.heading("drift", text="Trend" if exact else "Direction")
            tv.heading("vol", text="Volatility ×" if exact else "Volatility")
            tv.heading("end", text="End day" if exact else "Technical data")
            tv.delete(*tv.get_children())
            for rec in sorted(
                self.all_news,
                key=lambda r: (r["start_day"], r["end_day"], r["symbol"], r.get("title", ""))
            ):
                direction = "Positive" if rec["drift_shift"] > 0 else "Negative" if rec["drift_shift"] < 0 else "Uncertain"
                tv.insert("", "end", values=(
                    rec.get("title", ""),   # title ×3
                    rec["symbol"],          # sym ×2
                    f"{rec['drift_shift']*100:.3f}" if exact else direction,
                    f"{rec['vol_mult']:.2f}" if exact else "Hidden",
                    rec["start_day"],
                    rec["end_day"] if exact else "—",
                ))
        if hasattr(self, "_journalism_notebook"):
            self._refresh_journalism_newsroom()

    def _show_news_flash(self, record):
        """Display a blocking, explanatory market flash when notifications are enabled."""
        if not self.news_flash_enabled:
            return

        drift = float(record.get("drift_shift", 0.0))
        volatility = float(record.get("vol_mult", 1.0))
        if drift > 1e-9:
            direction, direction_color = "Positive pressure", "#237a3b"
        elif drift < -1e-9:
            direction, direction_color = "Negative pressure", "#a23434"
        else:
            direction, direction_color = "Uncertain direction", "#7a651f"
        magnitude = abs(drift)
        strength = "Low" if magnitude < 0.001 else "Moderate" if magnitude < 0.003 else "Strong"
        volatility_text = (
            "reduced" if volatility < 0.95 else
            "elevated" if volatility > 1.05 else
            "close to normal"
        )
        duration = max(0, int(record.get("end_day", 0)) - int(record.get("start_day", 0)))

        popup = tk.Toplevel(self.root)
        popup.title("Market flash")
        popup.transient(self.root)
        popup.resizable(False, False)
        popup.configure(background="#f7f4ea")
        popup.attributes("-topmost", True)

        body = tk.Frame(popup, background="#f7f4ea", padx=20, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text="MARKET FLASH",
            background="#f7f4ea",
            foreground="#8b651d",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")
        tk.Label(
            body,
            text=record.get("title") or "Breaking market news",
            background="#f7f4ea",
            foreground="#202b36",
            font=("Segoe UI", 14, "bold"),
            justify="left",
            wraplength=520,
        ).pack(anchor="w", pady=(4, 12))

        details = tk.Frame(body, background="#ffffff", padx=12, pady=10)
        details.pack(fill="x")
        rows = [
            ("Affected asset", record.get("symbol", "Unknown")),
            ("Expected direction", direction),
            ("Volatility", volatility_text.capitalize()),
        ]
        if self.game.progression.has_capability("news_analysis"):
            rows.extend((
                ("Signal strength", strength),
                ("First-day shock", f"{float(record.get('initial_shock', 0.0)) * 100:+.3f}%"),
                ("Daily drift adjustment", f"{drift * 100:+.3f}%"),
                ("Exact volatility", f"x{volatility:.2f}"),
                ("Expected duration", f"{duration} market day{'s' if duration != 1 else ''}"),
                ("Theoretical cumulative drift", f"{drift * duration * 100:+.3f}%"),
            ))
        for index, (label, value) in enumerate(rows):
            tk.Label(
                details, text=label, background="#ffffff", foreground="#687481",
                font=("Segoe UI", 9), anchor="w",
            ).grid(row=index, column=0, sticky="w", pady=2)
            tk.Label(
                details, text=value, background="#ffffff",
                foreground=direction_color if label == "Expected direction" else "#263445",
                font=("Segoe UI", 9, "bold"), anchor="e",
            ).grid(row=index, column=1, sticky="e", padx=(28, 0), pady=2)
        details.columnconfigure(1, weight=1)

        tk.Label(
            body,
            text=(
                "This news changes the asset's expected daily movement and volatility; "
                "it does not guarantee that the next price move will follow the indicated direction."
            ),
            background="#f7f4ea",
            foreground="#596673",
            font=("Segoe UI", 9),
            justify="left",
            wraplength=520,
        ).pack(anchor="w", pady=(12, 14))

        def close_flash():
            if popup.winfo_exists():
                popup.destroy()

        ttk.Button(body, text="I understand — continue", command=close_flash).pack(anchor="e")
        popup.protocol("WM_DELETE_WINDOW", close_flash)
        popup.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - popup.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - popup.winfo_reqheight()) // 2
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.grab_set()
        popup.focus_force()
        self.root.wait_window(popup)

    def _open_journalism_newsroom(self):
        """Compatibility entry point: the newsroom now lives on the News page."""
        self._show("news")
        self._refresh_news_page()

    def _build_journalism_newsroom(self, popup):
        self._journalism_popup = popup
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(1, weight=1)
        self._journalism_status_var = tk.StringVar()
        ttk.Label(
            popup, textvariable=self._journalism_status_var,
            font=("Segoe UI", 10, "bold"), anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=10, pady=8)
        notebook = ttk.Notebook(popup)
        self._journalism_notebook = notebook
        notebook.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

        intelligence = ttk.Frame(notebook, padding=8)
        intelligence.columnconfigure(0, weight=1)
        intelligence.rowconfigure(0, weight=1)
        notebook.add(intelligence, text="Intelligence")
        columns = ("kind", "day", "target", "direction", "confidence", "status")
        self._journalism_intel_tv = ttk.Treeview(
            intelligence, columns=columns, show="headings", height=14
        )
        for key, title, width in (
            ("kind", "Type", 105), ("day", "Day", 70),
            ("target", "Target", 155), ("direction", "Direction", 95),
            ("confidence", "Confidence", 110), ("status", "Information", 410),
        ):
            self._journalism_intel_tv.heading(key, text=title)
            self._journalism_intel_tv.column(key, width=width, anchor="center" if key != "status" else "w")
        self._journalism_intel_tv.grid(row=0, column=0, columnspan=5, sticky="nsew")
        targets = ["All", *self.game.market.assets]
        targets.extend(
            f"{kind}:{ticker}"
            for kind, assets in self.game.market.assets.items()
            for ticker in assets
        )
        self._investigation_target_var = tk.StringVar(value="All")
        ttk.Combobox(
            intelligence, textvariable=self._investigation_target_var,
            values=targets, state="readonly", width=25,
        ).grid(row=1, column=0, sticky="w", pady=8)
        self._journalism_verify_btn = ttk.Button(
            intelligence, text="Verify selected lead", command=self._verify_selected_journalism_lead
        )
        self._journalism_verify_btn.grid(row=1, column=1, padx=4)
        self._journalism_investigate_btn = ttk.Button(
            intelligence, text="Start $3,000 investigation",
            command=self._start_journalism_investigation,
        )
        self._journalism_investigate_btn.grid(row=1, column=2, padx=4)
        self._journalism_keep_btn = ttk.Button(
            intelligence, text="Keep exclusive", command=self._keep_selected_journalism_intel
        )
        self._journalism_keep_btn.grid(row=1, column=3, padx=4)
        self._journalism_sell_btn = ttk.Button(
            intelligence, text="Offer to rival", command=self._offer_selected_journalism_intel
        )
        self._journalism_sell_btn.grid(row=1, column=4, padx=4)
        self._journalism_release_btn = ttk.Button(
            intelligence, text="Release publicly", command=self._release_selected_journalism_intel
        )
        self._journalism_release_btn.grid(row=3, column=4, padx=4, pady=6)
        self._journalism_result_var = tk.StringVar(value="Select an intelligence item.")
        ttk.Label(
            intelligence, textvariable=self._journalism_result_var,
            anchor="w", justify="left", wraplength=980,
        ).grid(row=2, column=0, columnspan=5, sticky="ew", pady=(2, 0))

        editorial = ttk.Frame(notebook, padding=10)
        editorial.columnconfigure(1, weight=1)
        editorial.rowconfigure(5, weight=1)
        notebook.add(editorial, text="Editorial desk")
        self._article_type_var = tk.StringVar(value=next(iter(self.game.market.assets)))
        self._article_ticker_var = tk.StringVar()
        self._article_tone_var = tk.StringVar(value="positive")
        self._article_disclosed_var = tk.BooleanVar(value=True)
        ttk.Label(editorial, text="Asset class").grid(row=0, column=0, sticky="w", pady=4)
        type_box = ttk.Combobox(
            editorial, textvariable=self._article_type_var,
            values=list(self.game.market.assets), state="readonly", width=20,
        )
        type_box.grid(row=0, column=1, sticky="w", pady=4)
        ttk.Label(editorial, text="Asset").grid(row=1, column=0, sticky="w", pady=4)
        self._article_ticker_box = ttk.Combobox(
            editorial, textvariable=self._article_ticker_var, state="readonly", width=20,
        )
        self._article_ticker_box.grid(row=1, column=1, sticky="w", pady=4)
        type_box.bind("<<ComboboxSelected>>", lambda _event: self._refresh_article_tickers())
        self._refresh_article_tickers()
        ttk.Label(editorial, text="Editorial tone").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(
            editorial, textvariable=self._article_tone_var,
            values=("positive", "negative", "neutral"), state="readonly", width=20,
        ).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Checkbutton(
            editorial, text="Disclose my position / sponsorship",
            variable=self._article_disclosed_var,
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=4)
        self._article_publish_btn = ttk.Button(
            editorial, text="Publish article", command=self._publish_journalism_article
        )
        self._article_publish_btn.grid(row=4, column=0, sticky="w", pady=8)
        commission_frame = ttk.LabelFrame(editorial, text="Rival commissions")
        commission_frame.grid(
            row=5, column=0, columnspan=2, sticky="nsew", pady=(8, 0)
        )
        commission_frame.columnconfigure(0, weight=1)
        commission_frame.rowconfigure(0, weight=1)
        self._journalism_commission_tv = ttk.Treeview(
            commission_frame,
            columns=(
                "rival", "asset", "tone", "exposure", "benefit",
                "fee", "share", "expires", "status",
            ),
            show="headings", height=10,
        )
        for key, title, width in (
            ("rival", "Client", 115), ("asset", "Requested asset", 125),
            ("tone", "Tone", 65), ("exposure", "Exposure", 95),
            ("benefit", "Est. benefit", 95), ("fee", "Fee", 85),
            ("share", "Benefit share", 90), ("expires", "Expires", 65),
            ("status", "Status / objective", 210),
        ):
            self._journalism_commission_tv.heading(key, text=title)
            self._journalism_commission_tv.column(
                key, anchor="w" if key == "status" else "center", width=width
            )
        self._journalism_commission_tv.grid(row=0, column=0, sticky="nsew")
        ttk.Button(
            commission_frame, text="Accept and publish selected commission",
            command=self._accept_journalism_commission,
        ).grid(row=1, column=0, sticky="e", pady=6)

        self._journalism_rival_var = tk.StringVar(
            value=self.game.opponents.opponents[0].id if self.game.opponents.opponents else ""
        )
        ttk.Label(
            intelligence, text="Buyer:"
        ).grid(row=3, column=2, sticky="e")
        ttk.Combobox(
            intelligence, textvariable=self._journalism_rival_var,
            values=[item.id for item in self.game.opponents.opponents],
            state="readonly", width=14,
        ).grid(row=3, column=3, sticky="w", pady=6)
        ttk.Label(
            intelligence,
            text=(
                "SPILLOVER = a weaker indirect reaction on a related asset caused by a primary "
                "news event. It is not an independent headline and may occasionally move in the "
                "opposite direction."
            ),
            anchor="w", justify="left", wraplength=980,
            foreground="#596673",
        ).grid(row=4, column=0, columnspan=5, sticky="ew", pady=(8, 0))

        performance = ttk.Frame(notebook, padding=10)
        performance.columnconfigure(0, weight=1)
        performance.rowconfigure(1, weight=1)
        notebook.add(performance, text="Newspaper performance")
        self._journalism_performance_var = tk.StringVar()
        ttk.Label(
            performance, textvariable=self._journalism_performance_var,
            anchor="w", justify="left", font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=0, sticky="ew", pady=(0, 8))
        performance_columns = (
            "day", "asset", "tone", "credibility", "audience",
            "readers", "reader_base", "revenue", "reputation",
        )
        self._journalism_performance_tv = ttk.Treeview(
            performance, columns=performance_columns, show="headings", height=16,
        )
        for key, title, width in (
            ("day", "Day", 55), ("asset", "Article target", 145),
            ("tone", "Tone", 80), ("credibility", "Credibility", 95),
            ("audience", "Audience result", 105), ("readers", "Article reads", 90),
            ("reader_base", "Reader base", 90),
            ("revenue", "Revenue", 100), ("reputation", "Rep. change", 95),
        ):
            self._journalism_performance_tv.heading(key, text=title)
            self._journalism_performance_tv.column(key, width=width, anchor="center")
        self._journalism_performance_tv.grid(row=1, column=0, sticky="nsew")
        self._refresh_journalism_newsroom()

    def _refresh_article_tickers(self):
        kind = self._article_type_var.get()
        values = list(self.game.market.assets.get(kind, {}))
        self._article_ticker_box.configure(values=values)
        if self._article_ticker_var.get() not in values:
            self._article_ticker_var.set(values[0] if values else "")

    def _show_journalism_article_result(self, article):
        audience = str(article.get("audience_level", "Regular")).upper()
        credibility = "CREDIBLE" if article.get("credible") else "INCORRECT"
        commission = float(article.get("commission_fee", 0.0))
        commission_line = (
            f"\nCommission already received: ${commission:,.2f}"
            if commission else ""
        )
        readership_after = int(article.get("readership_after", self.game.journalism.readership))
        readership_change = int(article.get("readership_change", 0))
        self._print_to_log(
            f"ARTICLE {audience} — {article['symbol']} — "
            f"{int(article.get('readers', 0)):,} readers — "
            f"+${float(article.get('editorial_revenue', 0.0)):,.2f} revenue"
        )
        messagebox.showinfo(
            f"Article result — {audience}",
            f"{article['symbol']} · {article['tone'].title()} article\n\n"
            f"Audience result: {audience}\n"
            f"Article reads: {int(article.get('readers', 0)):,}\n"
            f"Newspaper readers: {readership_after:,} ({readership_change:+,})\n"
            f"Editorial revenue: ${float(article.get('editorial_revenue', 0.0)):,.2f}\n"
            f"Credibility: {credibility}\n"
            f"Reputation: {float(article.get('reputation_change', 0.0)):+.0f}"
            f"{commission_line}",
            parent=self.root,
        )

    def _selected_journalism_item(self):
        selection = self._journalism_intel_tv.selection()
        if not selection:
            raise ValueError("Select an intelligence item first")
        kind, _, identifier = selection[0].partition(":")
        if kind not in {"lead", "report"}:
            raise ValueError("Select a source lead or investigation report")
        return kind, int(identifier)

    def _verify_selected_journalism_lead(self):
        try:
            kind, identifier = self._selected_journalism_item()
            if kind != "lead":
                raise ValueError("Only source leads can be verified")
            result = self.game.verify_journalism_lead(identifier)
            verification = result["verification"]
            self._journalism_result_var.set(
                f"Verification: {verification['credibility']}% · "
                f"{verification['impact_range']} · {verification['note']}"
            )
            self._autosave()
            self._refresh_journalism_newsroom()
        except Exception as exc:
            messagebox.showerror("Verification", str(exc), parent=self._journalism_popup)

    def _start_journalism_investigation(self):
        try:
            target = self._investigation_target_var.get()
            if not messagebox.askyesno(
                "Investigation",
                f"Spend $3,000 to investigate {target}?\n\n"
                "The report will arrive in 3–4 market days and inspect the following seven days.",
                parent=self._journalism_popup,
            ):
                return
            result = self.game.start_journalism_investigation(
                target
            )
            self._journalism_result_var.set(
                f"Investigation started. Report expected on day {result['complete_day']}."
            )
            self._autosave()
            self._refresh_journalism_newsroom()
        except Exception as exc:
            messagebox.showerror("Investigation", str(exc), parent=self._journalism_popup)

    def _publish_journalism_article(self, commission_id=None):
        try:
            symbol = f"{self._article_type_var.get()}:{self._article_ticker_var.get()}"
            disclosure = self._article_disclosed_var.get()
            warning = (
                "\n\nA concealed position or sponsorship can cause a $5,000 penalty and severe reputation loss."
                if not disclosure else ""
            )
            if not messagebox.askyesno(
                "Publish article",
                f"Publish a {self._article_tone_var.get()} article about {symbol}?{warning}",
                parent=self._journalism_popup,
            ):
                return
            result = self.game.publish_journalism_article(
                self._article_type_var.get(), self._article_ticker_var.get(),
                self._article_tone_var.get(), disclosure,
                commission_id,
            )
            suffix = " Conflict detected." if result["detected"] else ""
            self._journalism_result_var.set(
                f"Article scheduled for tomorrow. Its credibility and market response "
                f"will become visible when it is published.{suffix}"
            )
            self._autosave()
            self._refresh_journalism_newsroom()
        except Exception as exc:
            messagebox.showerror("Publishing", str(exc), parent=self._journalism_popup)

    def _accept_journalism_commission(self):
        selection = self._journalism_commission_tv.selection()
        if not selection:
            messagebox.showerror("Commission", "Select a commission first.", parent=self._journalism_popup)
            return
        commission_id = int(selection[0])
        commission = next(
            item for item in self.game.journalism.commissions
            if int(item["id"]) == commission_id
        )
        kind, ticker = commission["symbol"].split(":", 1)
        self._article_type_var.set(kind)
        self._refresh_article_tickers()
        self._article_ticker_var.set(ticker)
        self._article_tone_var.set(commission["tone"])
        self._publish_journalism_article(commission_id)

    def _keep_selected_journalism_intel(self):
        try:
            kind, identifier = self._selected_journalism_item()
            self.game.keep_journalism_intelligence(kind, identifier)
            self._journalism_result_var.set("Information kept exclusive for your own decisions.")
            self._autosave()
            self._refresh_journalism_newsroom()
        except Exception as exc:
            messagebox.showerror("Agency", str(exc), parent=self._journalism_popup)

    def _offer_selected_journalism_intel(self):
        try:
            kind, identifier = self._selected_journalism_item()
            rival_id = self._journalism_rival_var.get()
            valuation = self.game.journalism_intelligence_valuation(
                kind, identifier, rival_id
            )
            if not valuation.get("interested"):
                self._journalism_result_var.set(
                    f"Offer rejected before negotiation: {valuation['reason']}."
                )
                return
            asking_price = simpledialog.askfloat(
                "Offer private intelligence",
                f"Buyer: {valuation['opponent']}\n"
                f"Signal: {valuation['symbol']} · {valuation['direction']}\n"
                f"Quality: {valuation['quality']:.0f}% · {valuation['days_left']} day(s) early\n\n"
                "Enter your asking price:",
                parent=self._journalism_popup, minvalue=1.0,
            )
            if asking_price is None:
                return
            result = self.game.offer_journalism_intelligence(
                kind, identifier, rival_id, asking_price
            )
            if result["status"] == "counter":
                counter = float(result["counter_offer"])
                if not messagebox.askyesno(
                    "Counter-offer",
                    f"{result['opponent']} refuses ${asking_price:,.2f} and offers "
                    f"${counter:,.2f}.\n\nAccept this counter-offer?",
                    parent=self._journalism_popup,
                ):
                    self._journalism_result_var.set(
                        f"Counter-offer from {result['opponent']} declined. The information remains yours."
                    )
                    return
                result = self.game.accept_journalism_counteroffer(
                    kind, identifier, rival_id, counter
                )
            if result["status"] == "rejected":
                self._journalism_result_var.set(
                    f"Offer rejected: {result['reason']}. The information remains yours."
                )
                return
            self._journalism_result_var.set(
                f"Private intelligence sold to {result['opponent']} for ${result['payment']:,.2f}. "
                f"{result['rival_response']}."
            )
            self._autosave()
            self._refresh_journalism_newsroom()
        except Exception as exc:
            messagebox.showerror("Agency", str(exc), parent=self._journalism_popup)

    def _release_selected_journalism_intel(self):
        try:
            kind, identifier = self._selected_journalism_item()
            result = self.game.release_journalism_intelligence(kind, identifier)
            self._journalism_result_var.set(
                "Intelligence scheduled for public release. Audience, revenue and reputation "
                "will be resolved on publication day."
            )
            self._autosave()
            self._refresh_journalism_newsroom()
        except Exception as exc:
            messagebox.showerror("Agency", str(exc), parent=self._journalism_popup)

    def _refresh_journalism_newsroom(self):
        popup = getattr(self, "_journalism_popup", None)
        try:
            if popup is None or not popup.winfo_exists():
                return
        except Exception:
            return
        unlocked = self.game.progression.has_capability("news_analysis")
        if hasattr(self, "_journalism_notebook"):
            for tab_id in self._journalism_notebook.tabs():
                self._journalism_notebook.tab(
                    tab_id, state="normal" if unlocked else "disabled"
                )
        if not unlocked:
            self._journalism_status_var.set(
                "LOCKED — Purchase News Analysis Desk in the Journalist specialization "
                "to open the newsroom."
            )
            self._journalism_result_var.set(
                "The general News feed remains available without specialist tools."
            )
            self._journalism_verify_btn.configure(state="disabled")
            self._journalism_investigate_btn.configure(state="disabled")
            self._journalism_keep_btn.configure(state="disabled")
            self._journalism_sell_btn.configure(state="disabled")
            self._journalism_release_btn.configure(state="disabled")
            self._article_publish_btn.configure(state="disabled")
            return
        self.game.update_journalism()
        manager = self.game.journalism
        active = manager.active_investigation
        investigation_text = (
            f"Investigation: {active['target']} → day {active['complete_day']}"
            if active else f"Investigation ready day {manager.investigation_ready_day}"
        )
        last_article = manager.publications[-1] if manager.publications else None
        article_text = ""
        if last_article and last_article.get("resolution_applied"):
            article_text = (
                f" · last article: {'credible' if last_article['credible'] else 'backlash'} "
                f"({last_article['reputation_change']:+.0f} reputation)"
            )
        self._journalism_status_var.set(
            f"Reputation {manager.reputation:.0f}/100 · verification ready day "
            f"{manager.verify_ready_day} · {investigation_text} · editorial ready day "
            f"{manager.article_ready_day}{article_text}"
        )
        tree = self._journalism_intel_tv
        tree.delete(*tree.get_children())
        timeline_rows = []
        for lead in manager.leads:
            verification = lead.get("verification") or {}
            confidence = (
                f"{verification['credibility']}%" if verification
                else f"source {lead['source_reliability']:.0%}"
            )
            status = verification.get("note", "Unverified rumor")
            if lead.get("outcome"):
                status += f" · outcome: {lead['outcome']}"
            if lead.get("commercialized"):
                status += f" · {lead['commercialized']}"
            values = (
                "Agency scoop" if lead.get("agency_lead") else "Rumor",
                lead["event_day"], lead["claimed_symbol"],
                lead["claimed_direction"], confidence, status,
            )
            timeline_rows.append((
                int(lead["event_day"]), len(timeline_rows),
                f"lead:{lead['id']}", values,
            ))
        for index, report in enumerate(manager.investigation_reports):
            values = (
                "Investigation", report["reported_day"], report.get("symbol", report["target"]),
                report.get("direction", "—"),
                f"{report.get('confidence', 0)}%" if report.get("found") else "—",
                report["summary"] + (f" · {report['commercialized']}" if report.get("commercialized") else ""),
            )
            timeline_rows.append((
                int(report["reported_day"]), len(timeline_rows),
                f"report:{index}", values,
            ))
        if self.game.progression.has_capability("sector_intelligence"):
            for effect in self.game.market.scheduled_between(
                self.game.market.day + 1, self.game.market.day + 7
            ):
                if effect.is_secondary:
                    values = (
                        "Spillover", effect.start_day,
                        f"{effect.type_asset}:{effect.ticker}",
                        "positive" if effect.drift_shift >= 0 else "negative",
                        "sector map",
                        f"Linked to {effect.source_symbol} · {abs(effect.drift_shift) * 100:.3f} pp/day",
                    )
                    timeline_rows.append((
                        int(effect.start_day), len(timeline_rows),
                        f"spill:{effect.event_id}:{effect.ticker}", values,
                    ))
        for _day, _order, item_id, values in sorted(
            timeline_rows, key=lambda row: (row[0], row[1]), reverse=True
        ):
            tree.insert("", "end", iid=item_id, values=values)
        commissions = self._journalism_commission_tv
        commissions.delete(*commissions.get_children())
        for item in reversed(manager.commissions):
            commissions.insert("", "end", iid=str(item["id"]), values=(
                item["opponent_name"], item["symbol"], item["tone"],
                f"${float(item.get('exposure', 0.0)):,.0f}",
                f"${float(item.get('expected_benefit', 0.0)):,.0f}",
                f"${item['fee']:,.2f}",
                f"{float(item.get('benefit_share_pct', 0.0)):.1f}%",
                item["expires_day"],
                f"{item['status']} · {item.get('objective', 'Legacy commission')}",
            ))
        if hasattr(self, "_journalism_performance_tv"):
            stats = manager.newspaper_stats()
            self._journalism_performance_var.set(
                f"REPUTATION  {stats['reputation']:.0f}/100     "
                f"NEWSPAPER READERS  {stats['readership']:,}     "
                f"ARTICLES  {stats['articles']}     TOTAL ARTICLE READS  {stats['total_readers']:,}     "
                f"AVERAGE READS  {stats['average_readers']:,.0f}\n"
                f"CREDIBLE  {stats['credible_rate']:.1f}%     HITS  {stats['hits']}     "
                f"VIRAL HITS  {stats['viral_hits']}     COMMISSIONS  {stats['commissions']}     "
                f"CONFLICTS DETECTED  {stats['conflicts_detected']}\n"
                f"EDITORIAL REVENUE  ${stats['revenue']:,.2f}     "
                f"AVERAGE REVENUE  ${stats['average_revenue']:,.2f}"
            )
            performance = self._journalism_performance_tv
            performance.delete(*performance.get_children())
            for index, article in reversed(list(enumerate(manager.publications))):
                resolved = bool(article.get("resolution_applied"))
                performance.insert("", "end", iid=str(index), values=(
                    article["day"], article["symbol"], article["tone"],
                    ("Credible" if article.get("credible") else "Incorrect")
                    if resolved else "Pending",
                    article.get("audience_level", "Pending") if resolved else "Pending",
                    f"{int(article.get('readers', 0)):,}" if resolved else "—",
                    f"{int(article.get('readership_after', stats['readership'])):,}"
                    if resolved else "—",
                    f"${float(article.get('editorial_revenue', 0.0)):,.2f}"
                    if resolved else "—",
                    f"{float(article.get('reputation_change', 0.0)):+.0f}"
                    if resolved else "—",
                ))
        self._journalism_verify_btn.configure(
            state="normal" if self.game.progression.has_capability("verification_cell") else "disabled"
        )
        self._journalism_investigate_btn.configure(
            state="normal" if self.game.progression.has_capability("investigation_unit") else "disabled"
        )
        self._article_publish_btn.configure(
            state="normal" if self.game.progression.has_capability("editorial_desk") else "disabled"
        )
        agency_state = "normal" if self.game.progression.has_capability("global_news_agency") else "disabled"
        self._journalism_keep_btn.configure(state=agency_state)
        self._journalism_sell_btn.configure(state=agency_state)
        self._journalism_release_btn.configure(state=agency_state)



    def _build_positions_page(self):
        page = ttk.Frame(self.container, padding=8)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(4, weight=1)
        self.pages["positions"] = page

        hdr = ttk.Frame(page)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(hdr, text="Positions", font=("Segoe UI", 12, "bold")).pack(side="left")
        ttk.Button(hdr, text="Dashboard", command=lambda: self._show("dashboard")).pack(side="right", padx=4)
        ttk.Button(
            hdr,
            text="Refresh",
            command=lambda: self._refresh_positions_page(force=True),
        ).pack(side="right")

        metrics = ttk.Frame(page)
        metrics.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self._position_metric_vars = {}
        for index, (key, title) in enumerate((
            ("market_value", "Positions value"),
            ("unrealized", "Unrealized P&L"),
            ("daily", "Day P&L"),
            ("fees", "Fees paid"),
            ("count", "Open positions"),
        )):
            metrics.columnconfigure(index, weight=1, uniform="position_metric")
            card = ttk.LabelFrame(metrics, text=title, padding=(8, 4))
            card.grid(
                row=0,
                column=index,
                sticky="nsew",
                padx=(0 if index == 0 else 3, 0),
            )
            variable = tk.StringVar(value="—")
            self._position_metric_vars[key] = variable
            ttk.Label(card, textvariable=variable, font=("Segoe UI", 10, "bold"), anchor="center").pack(fill="x")

        overview = ttk.Frame(page)
        overview.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        overview.columnconfigure(0, weight=3, uniform="position_overview")
        overview.columnconfigure(1, weight=2, uniform="position_overview")

        allocations = ttk.Frame(overview)
        allocations.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        allocations.columnconfigure(0, weight=1)
        allocations.columnconfigure(1, weight=1)
        allocations.rowconfigure(0, weight=1)
        by_type = ttk.LabelFrame(allocations, text="Allocation by asset type", padding=4)
        by_type.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        by_position = ttk.LabelFrame(allocations, text="Allocation by position", padding=4)
        by_position.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        self._allocation_type_canvas = tk.Canvas(by_type, height=150, highlightthickness=0, background="white")
        self._allocation_type_canvas.pack(fill="both", expand=True)
        self._allocation_position_canvas = tk.Canvas(by_position, height=150, highlightthickness=0, background="white")
        self._allocation_position_canvas.pack(fill="both", expand=True)
        self._allocation_type_canvas.bind("<Configure>", lambda _event: self._redraw_position_allocations())
        self._allocation_position_canvas.bind("<Configure>", lambda _event: self._redraw_position_allocations())

        trades_frame = ttk.LabelFrame(overview, text="Last trades", padding=4)
        trades_frame.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        trades_frame.columnconfigure(0, weight=1)
        trades_frame.rowconfigure(0, weight=1)
        self._position_trades_tv = ttk.Treeview(
            trades_frame,
            columns=("day", "side", "asset", "qty", "price"),
            show="headings",
            height=7,
            selectmode="none",
        )
        for column, title, width in (
            ("day", "Day", 42),
            ("side", "Side", 48),
            ("asset", "Asset", 115),
            ("qty", "Qty", 48),
            ("price", "Execution price", 95),
        ):
            self._position_trades_tv.heading(column, text=title)
            self._position_trades_tv.column(column, width=width, anchor="center")
        self._position_trades_tv.tag_configure("buy", foreground="#237a3b")
        self._position_trades_tv.tag_configure("sell", foreground="#a23434")
        self._position_trades_tv.grid(row=0, column=0, sticky="nsew")

        filters = ttk.Frame(page)
        filters.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        self._position_search_var = tk.StringVar()
        self._position_type_filter = tk.StringVar(value="All")
        self._position_performance_filter = tk.StringVar(value="All")
        self._position_ownership_filter = tk.StringVar(value="All")
        ttk.Label(filters, text="Search").pack(side="left")
        ttk.Entry(filters, textvariable=self._position_search_var, width=18).pack(side="left", padx=(4, 12))
        ttk.Label(filters, text="Type").pack(side="left")
        self._position_type_combo = ttk.Combobox(filters, textvariable=self._position_type_filter, state="readonly", width=13)
        self._position_type_combo.pack(side="left", padx=(4, 12))
        ttk.Label(filters, text="Performance").pack(side="left")
        ttk.Combobox(
            filters, textvariable=self._position_performance_filter,
            values=("All", "Gainers", "Losers", "Flat"), state="readonly", width=10,
        ).pack(side="left", padx=(4, 12))
        ttk.Label(filters, text="Ownership").pack(side="left")
        ttk.Combobox(
            filters, textvariable=self._position_ownership_filter,
            values=("All", "Normal", "Over 100%"), state="readonly", width=11,
        ).pack(side="left", padx=(4, 0))

        tv = ttk.Treeview(
            page,
            columns=("sym", "qty", "buy", "price", "value", "ownership", "ownership_bar"),
            show="headings",
            height=12,
        )
        for col, text, w in (
            ("sym", "Ticker", 100),
            ("qty", "Qty", 80),
            ("buy", "Buy avg", 120),
            ("price", "Price", 120),
            ("value", "Value", 140),
            ("ownership", "Ownership", 100),
            ("ownership_bar", "Ownership progress", 160),
        ):
            tv.heading(col, text=text, anchor="center", command=lambda name=col: self._sort_positions(name))
            tv.column(col, width=w, anchor="center")
        tv.grid(row=4, column=0, sticky="nsew")
        self._pos_tv = tv
        self._position_sort_column = "value"
        self._position_sort_reverse = True
        self._position_progressbars = []
        tv.bind("<Configure>", self._schedule_position_progressbar_layout, add="+")
        tv.bind("<MouseWheel>", self._schedule_position_progressbar_layout, add="+")
        tv.bind("<Double-1>", self._select_position_from_table, add="+")
        tv.tag_configure("pnl_pos", foreground="#0a7a00")
        tv.tag_configure("pnl_neg", foreground="#b00020")
        tv.tag_configure("pnl_neu", foreground="#000000")
        tv.tag_configure("ownership_over", foreground="#b00020")
        for variable in (
            self._position_search_var,
            self._position_type_filter,
            self._position_performance_filter,
            self._position_ownership_filter,
        ):
            variable.trace_add("write", lambda *_args: self._refresh_positions_page())

        trader_rows = ttk.Frame(page)
        trader_rows.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        trader_rows.columnconfigure(0, weight=1)
        trader_rows.columnconfigure(1, weight=2)
        short_frame = ttk.LabelFrame(trader_rows, text="Short positions", padding=4)
        short_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        order_frame = ttk.LabelFrame(trader_rows, text="Open managed orders", padding=4)
        order_frame.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self._position_shorts_tv = ttk.Treeview(
            short_frame, columns=("asset", "qty", "average", "pnl"),
            show="headings", height=4, selectmode="none",
        )
        for column, title, width in (
            ("asset", "Asset", 110), ("qty", "Qty", 65),
            ("average", "Average", 85), ("pnl", "P&L", 90),
        ):
            self._position_shorts_tv.heading(column, text=title)
            self._position_shorts_tv.column(column, width=width, anchor="center")
        self._position_shorts_tv.pack(fill="both", expand=True)
        self._position_orders_tv = ttk.Treeview(
            order_frame, columns=("id", "kind", "asset", "qty", "trigger", "expiry"),
            show="headings", height=4, selectmode="none",
        )
        for column, title, width in (
            ("id", "#", 35), ("kind", "Order", 105), ("asset", "Asset", 110),
            ("qty", "Qty", 65), ("trigger", "Trigger", 85), ("expiry", "Expires", 70),
        ):
            self._position_orders_tv.heading(column, text=title)
            self._position_orders_tv.column(column, width=width, anchor="center")
        self._position_orders_tv.pack(fill="both", expand=True)
        self._refresh_positions_page()

    def _refresh_positions_page(self, force=False):
        refresh_signature = self._position_refresh_signature()
        if not force and refresh_signature == getattr(self, "_last_position_refresh_signature", None):
            return
        self._last_position_refresh_signature = refresh_signature

        tv = self._pos_tv
        for _, progressbar in self._position_progressbars:
            progressbar.destroy()
        self._position_progressbars.clear()
        tv.delete(*tv.get_children())

        pf = self.game.portfolio
        rows = self._position_rows()
        self._refresh_position_metrics(rows)
        self._refresh_position_allocations(rows)
        self._refresh_position_trades()
        self._refresh_position_trader_rows()
        available_types = ["All"] + sorted({row["type"] for row in rows})
        self._position_type_combo["values"] = available_types
        if self._position_type_filter.get() not in available_types:
            self._position_type_filter.set("All")
        if not pf.positions:
            self._update_position_headings()
            return

        # dict ticker -> avg buy price (si pas encore implémenté, fallback vide)
        avg_map = getattr(pf, "avg_buy_price", {}) or {}

        for raw_ticker, (type_asset, qty) in self._filtered_position_items(rows):
            # prix actuel
            price = float(self.game.market.quote(type_asset, raw_ticker))

            # prix d'achat moyen pondéré (fallback: prix actuel si inconnu)
            buy = float(avg_map.get(raw_ticker, price))

            pnl_unit = price - buy
            pnl_total = pnl_unit * qty

            buy_txt = f"{buy:,.2f}"
            price_txt = f"{price:,.2f} ({pnl_unit:+,.2f})"
            value_txt = f"{qty * price:,.2f} ({pnl_total:+,.2f})"
            asset = self.game.market.assets[type_asset][raw_ticker]
            ownership = asset.ownership_percent(qty)
            ownership_txt = "N/A" if ownership is None else f"{ownership:.2f} %"

            if pnl_unit > 1e-9:
                tag = "pnl_pos"
            elif pnl_unit < -1e-9:
                tag = "pnl_neg"
            else:
                tag = "pnl_neu"
            if ownership is not None and ownership > 100.0:
                tag = "ownership_over"

            item_id = tv.insert(
                "",
                "end",
                values=(
                    f"{type_asset}:{raw_ticker}", qty, buy_txt, price_txt, value_txt,
                    ownership_txt, "N/A" if ownership is None else "",
                ),
                tags=(tag,),
            )
            if ownership is not None:
                progressbar = ttk.Progressbar(
                    tv,
                    orient="horizontal",
                    mode="determinate",
                    maximum=100,
                    value=max(0.0, min(100.0, float(ownership))),
                )
                self._position_progressbars.append((item_id, progressbar))

        self._update_position_headings()
        self._schedule_position_progressbar_layout()

    def _position_refresh_signature(self):
        portfolio = self.game.portfolio
        positions = []
        for ticker, (asset_type, qty) in sorted(portfolio.positions.items()):
            asset = self.game.market.assets[asset_type][ticker]
            positions.append((
                ticker,
                asset_type,
                qty,
                float(portfolio.avg_buy_price.get(ticker, asset.price)),
                float(asset.price),
                None if asset.total_units is None else float(asset.total_units),
            ))
        return (
            self.game.market.day,
            tuple(positions),
            float(portfolio.total_fees_paid),
            tuple(
                (trade.day, trade.ticker, trade.side, trade.qty, float(trade.price))
                for trade in portfolio.trades[-10:]
            ),
            tuple(sorted(portfolio.short_positions.items())),
            round(portfolio.short_collateral, 2),
            round(portfolio.margin_debt, 2),
            tuple(
                (order.id, order.status, round(order.trigger_price, 4))
                for order in self.game.trader.orders
                if order.status == "OPEN"
            ),
            self._position_search_var.get(),
            self._position_type_filter.get(),
            self._position_performance_filter.get(),
            self._position_ownership_filter.get(),
            self._position_sort_column,
            self._position_sort_reverse,
        )

    def _refresh_position_trader_rows(self):
        shorts = self._position_shorts_tv
        shorts.delete(*shorts.get_children())
        for ticker, (asset_type, qty) in self.game.portfolio.short_positions.items():
            price = self.game.market.quote(asset_type, ticker)
            average = self.game.portfolio.avg_short_price.get(ticker, price)
            shorts.insert("", "end", values=(
                f"{asset_type}:{ticker}", f"{qty:,}", f"${average:,.2f}",
                f"${(average - price) * qty:+,.2f}",
            ))
        orders = self._position_orders_tv
        orders.delete(*orders.get_children())
        for order in self.game.trader.orders:
            if order.status != "OPEN":
                continue
            orders.insert("", "end", values=(
                order.id, order.kind, order.symbol, f"{order.qty:,}",
                f"${order.trigger_price:,.2f}", order.expires_day or "GTC",
            ))

    def _refresh_position_trades(self):
        tree = self._position_trades_tv
        tree.delete(*tree.get_children())
        for trade in reversed(self.game.portfolio.trades[-10:]):
            side = trade.side.upper()
            tree.insert(
                "",
                "end",
                values=(trade.day, side, trade.ticker, f"{trade.qty:,}", f"${trade.price:,.2f}"),
                tags=(side.lower(),),
            )

    def _position_rows(self):
        portfolio = self.game.portfolio
        avg_map = getattr(portfolio, "avg_buy_price", {}) or {}
        rows = []
        for ticker, (asset_type, qty) in portfolio.positions.items():
            price = float(self.game.market.quote(asset_type, ticker))
            buy = float(avg_map.get(ticker, price))
            asset = self.game.market.assets[asset_type][ticker]
            ownership = asset.ownership_percent(qty)
            previous_price = self._previous_position_price(asset_type, ticker)
            rows.append({
                "sym": f"{asset_type}:{ticker}".lower(),
                "ticker": ticker,
                "name": asset.name,
                "type": asset_type,
                "qty": qty,
                "buy": buy,
                "price": price,
                "value": qty * price,
                "pnl_total": (price - buy) * qty,
                "daily_pnl": 0.0 if previous_price is None else (price - previous_price) * qty,
                "ownership": ownership,
                "ownership_bar": -1.0 if ownership is None else ownership,
            })
        return rows

    def _previous_position_price(self, asset_type, ticker):
        current_day = self.game.market.day
        for day, price in reversed(self.asset_hist.get(f"{asset_type}:{ticker}", [])):
            if int(day) < current_day:
                return float(price)
        return None

    def _refresh_position_metrics(self, rows):
        market_value = sum(row["value"] for row in rows)
        cost = sum(row["buy"] * row["qty"] for row in rows)
        unrealized = market_value - cost
        unrealized_pct = 100.0 * unrealized / cost if cost else 0.0
        daily = sum(row["daily_pnl"] for row in rows)
        short_liability = sum(
            qty * self.game.market.quote(asset_type, ticker)
            for ticker, (asset_type, qty) in self.game.portfolio.short_positions.items()
        )
        values = {
            "market_value": f"${market_value - short_liability:,.2f}",
            "unrealized": f"{unrealized:+,.2f} ({unrealized_pct:+.2f}%)",
            "daily": f"{daily:+,.2f}",
            "fees": f"${self.game.portfolio.total_fees_paid:,.2f}",
            "count": str(len(rows) + len(self.game.portfolio.short_positions)),
        }
        for key, value in values.items():
            self._position_metric_vars[key].set(value)

    def _refresh_position_allocations(self, rows):
        type_values = {}
        for row in rows:
            type_values[row["type"]] = type_values.get(row["type"], 0.0) + row["value"]
        self._position_type_allocation = sorted(type_values.items(), key=lambda item: item[1], reverse=True)
        self._position_asset_allocation = sorted(
            ((row["ticker"], row["value"]) for row in rows),
            key=lambda item: item[1],
            reverse=True,
        )
        self._redraw_position_allocations()

    def _redraw_position_allocations(self):
        if not hasattr(self, "_allocation_type_canvas"):
            return
        self._draw_allocation(self._allocation_type_canvas, getattr(self, "_position_type_allocation", []))
        self._draw_allocation(
            self._allocation_position_canvas,
            getattr(self, "_position_asset_allocation", []),
            maximum_segments=6,
        )

    @staticmethod
    def _draw_allocation(canvas, entries, maximum_segments=None):
        canvas.delete("all")
        width = max(200, canvas.winfo_width())
        height = max(70, canvas.winfo_height())
        entries = [
            (label, max(0.0, value))
            for label, value in entries
            if value > 0
        ]
        total = sum(value for _, value in entries)
        if total <= 0:
            canvas.create_text(width / 2, height / 2, text="No positions", fill="#777")
            return

        # Keep small slices from overwhelming the chart and its legend.
        visible = [(label, value) for label, value in entries if value / total >= 0.03]
        other_value = sum(value for _, value in entries if value / total < 0.03)
        if maximum_segments and len(visible) + bool(other_value) > maximum_segments:
            kept = visible[:maximum_segments - 1]
            other_value += sum(value for _, value in visible[maximum_segments - 1:])
            visible = kept
        if other_value:
            visible.append(("Other", other_value))
        entries = visible

        colors = ("#2878b5", "#46a646", "#f2a93b", "#d9534f", "#8657a5", "#2aa6a4", "#7f8c8d")

        diameter = min(160, height - 16, width * 0.46)
        legend_labels = [
            f"{str(label).replace('_', ' ')} {100 * value / total:.1f}%"
            for label, value in entries
        ]
        legend_block_width = min(
            175,
            max(105, max(len(label) for label in legend_labels) * 7 + 16),
        )
        group_width = diameter + 18 + legend_block_width
        left = max(8, (width - group_width) / 2)
        top = (height - diameter) / 2
        if len(entries) == 1:
            canvas.create_oval(
                left,
                top,
                left + diameter,
                top + diameter,
                fill=colors[0],
                outline="white",
                width=1,
            )
        else:
            start_angle = 90.0
            for index, (_label, value) in enumerate(entries):
                extent = -360.0 * value / total
                canvas.create_arc(
                    left,
                    top,
                    left + diameter,
                    top + diameter,
                    start=start_angle,
                    extent=extent,
                    fill=colors[index % len(colors)],
                    outline="white",
                    width=1,
                )
                start_angle += extent

        hole_margin = diameter * 0.27
        canvas.create_oval(
            left + hole_margin,
            top + hole_margin,
            left + diameter - hole_margin,
            top + diameter - hole_margin,
            fill="white",
            outline="white",
        )
        center_x = left + diameter / 2
        center_y = top + diameter / 2
        canvas.create_text(center_x, center_y - 7, text="Total", fill="#666", font=("Segoe UI", 7))
        canvas.create_text(
            center_x,
            center_y + 7,
            text=_format_compact_currency(total),
            fill="#222",
            font=("Segoe UI", 8, "bold"),
        )

        legend_left = left + diameter + 18
        legend_width = max(90, width - legend_left - 6)
        columns = 1
        rows = (len(entries) + columns - 1) // columns
        row_height = 18
        legend_top = max(4, (height - rows * row_height) / 2)
        column_width = legend_width / columns
        for index, (label, value) in enumerate(entries):
            column, row = index // rows, index % rows
            x = legend_left + column * column_width
            y = legend_top + row * row_height
            canvas.create_oval(x, y + 3, x + 10, y + 13, fill=colors[index % len(colors)], outline="")
            display_label = str(label).replace("_", " ")
            canvas.create_text(
                x + 14,
                y + 8,
                text=f"{display_label} {100 * value / total:.1f}%",
                anchor="w",
                font=("Segoe UI", 8),
            )

    def _filtered_position_items(self, rows):
        search = self._position_search_var.get().strip().lower()
        type_filter = self._position_type_filter.get()
        performance = self._position_performance_filter.get()
        ownership_filter = self._position_ownership_filter.get()
        filtered = []
        for row in rows:
            if search and search not in row["ticker"].lower() and search not in row["name"].lower():
                continue
            if type_filter != "All" and row["type"] != type_filter:
                continue
            if performance == "Gainers" and row["pnl_total"] <= 1e-9:
                continue
            if performance == "Losers" and row["pnl_total"] >= -1e-9:
                continue
            if performance == "Flat" and abs(row["pnl_total"]) > 1e-9:
                continue
            is_over = row["ownership"] is not None and row["ownership"] > 100.0
            if ownership_filter == "Normal" and is_over:
                continue
            if ownership_filter == "Over 100%" and not is_over:
                continue
            filtered.append(row)
        def sort_key(row):
            value = row[self._position_sort_column]
            return -1.0 if value is None else value

        filtered.sort(key=sort_key, reverse=self._position_sort_reverse)
        return [(row["ticker"], (row["type"], row["qty"])) for row in filtered]

    def _sort_positions(self, column):
        if self._position_sort_column == column:
            self._position_sort_reverse = not self._position_sort_reverse
        else:
            self._position_sort_column = column
            self._position_sort_reverse = column != "sym"
        self._refresh_positions_page()

    def _update_position_headings(self):
        labels = {
            "sym": "Ticker", "qty": "Qty", "buy": "Buy avg", "price": "Price",
            "value": "Value", "ownership": "Ownership", "ownership_bar": "Ownership progress",
        }
        arrow = " ▼" if self._position_sort_reverse else " ▲"
        for column, label in labels.items():
            self._pos_tv.heading(
                column,
                text=label + (arrow if column == self._position_sort_column else ""),
            )

    def _schedule_position_progressbar_layout(self, _event=None):
        self.root.after_idle(self._layout_position_progressbars)

    def _layout_position_progressbars(self):
        if not hasattr(self, "_pos_tv") or not self._pos_tv.winfo_exists():
            return
        self._pos_tv.update_idletasks()
        for item_id, progressbar in self._position_progressbars:
            cell = self._pos_tv.bbox(item_id, "ownership_bar")
            if not cell:
                progressbar.place_forget()
                continue
            x, y, width, height = cell
            progressbar.place(
                x=x + 8,
                y=y + 5,
                width=max(1, width - 16),
                height=max(8, height - 10),
            )

    def _show_achievement_popup(self, definitions):
        if not definitions:
            return
        if not hasattr(self, "_achievement_popup_queue"):
            self._achievement_popup_queue = []
        self._achievement_popup_queue.extend(definitions)
        active = getattr(self, "_achievement_popup", None)
        if active is not None and active.winfo_exists():
            return
        self._display_achievement_popup()

    def _display_achievement_popup(self):
        queued = getattr(self, "_achievement_popup_queue", [])
        if not queued:
            return
        definitions = list(queued)
        queued.clear()

        popup = tk.Toplevel(self.root)
        self._achievement_popup = popup
        popup.title("Achievement unlocked")
        popup.configure(background="#eef8f1")
        popup.resizable(False, False)
        popup.transient(self.root)
        popup.attributes("-topmost", True)

        body = tk.Frame(
            popup,
            background="#eef8f1",
            highlightbackground="#79ad88",
            highlightthickness=1,
            padx=18,
            pady=15,
        )
        body.pack(fill="both", expand=True)
        title = "Achievement unlocked" if len(definitions) == 1 else f"{len(definitions)} achievements unlocked"
        tk.Label(
            body,
            text=title,
            background="#eef8f1",
            foreground="#245c35",
            font=("Segoe UI", 14, "bold"),
        ).pack(anchor="w")

        if len(definitions) == 1:
            definition = definitions[0]
            tk.Label(
                body,
                text=definition.title,
                background="#eef8f1",
                foreground="#1f2f27",
                font=("Segoe UI", 12, "bold"),
            ).pack(anchor="w", pady=(10, 2))
            tk.Label(
                body,
                text=definition.description,
                background="#eef8f1",
                foreground="#53645a",
                font=("Segoe UI", 9),
                wraplength=390,
                justify="left",
            ).pack(anchor="w")
            tk.Label(
                body,
                text=f"+{definition.points} points",
                background="#eef8f1",
                foreground="#4d8b61",
                font=("Segoe UI", 10, "bold"),
            ).pack(anchor="w", pady=(7, 0))
        else:
            for definition in definitions[:6]:
                tk.Label(
                    body,
                    text=f"•  {definition.title}   +{definition.points} pts",
                    background="#eef8f1",
                    foreground="#31483a",
                    font=("Segoe UI", 10, "bold"),
                    anchor="w",
                ).pack(fill="x", pady=(7, 0))
            if len(definitions) > 6:
                tk.Label(
                    body,
                    text=f"+ {len(definitions) - 6} more — open the Achievements page to see them.",
                    background="#eef8f1",
                    foreground="#68786e",
                    font=("Segoe UI", 9),
                ).pack(anchor="w", pady=(8, 0))

        actions = tk.Frame(body, background="#eef8f1")
        actions.pack(fill="x", pady=(14, 0))

        def close_popup(show_page=False):
            if popup.winfo_exists():
                popup.destroy()
            self._achievement_popup = None
            if show_page:
                self._show("achievements")
                self._refresh_achievements_page(force=True)
            if self._achievement_popup_queue:
                self.root.after(150, self._display_achievement_popup)

        ttk.Button(
            actions,
            text="View achievements",
            command=lambda: close_popup(show_page=True),
        ).pack(side="left")
        ttk.Button(actions, text="Close", command=close_popup).pack(side="right")

        popup.update_idletasks()
        root_x = self.root.winfo_rootx()
        root_y = self.root.winfo_rooty()
        root_width = self.root.winfo_width()
        popup_width = popup.winfo_reqwidth()
        popup_height = popup.winfo_reqheight()
        x = root_x + max(12, root_width - popup_width - 24)
        y = root_y + 48
        popup.geometry(f"+{x}+{y}")
        popup.after(500, lambda: popup.attributes("-topmost", False) if popup.winfo_exists() else None)
        popup.after(6500, close_popup)

    def _build_achievements_page(self):
        page = ttk.Frame(self.container, padding=10)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        self.pages["achievements"] = page

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(header, text="Achievements", font=("Segoe UI", 15, "bold")).pack(side="left")
        ttk.Button(header, text="Dashboard", command=lambda: self._show("dashboard")).pack(side="right")
        ttk.Button(
            header,
            text="Refresh",
            command=lambda: self._refresh_achievements_page(force=True),
        ).pack(side="right", padx=(0, 6))

        summary = ttk.Frame(page)
        summary.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        summary.columnconfigure(1, weight=1)
        self._achievement_summary_var = tk.StringVar(value="0 achievements unlocked")
        self._achievement_points_var = tk.StringVar(value="0 points")
        ttk.Label(
            summary,
            textvariable=self._achievement_summary_var,
            font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=(0, 12))
        self._achievement_overall_bar = ttk.Progressbar(
            summary, orient="horizontal", mode="determinate", maximum=100,
        )
        self._achievement_overall_bar.grid(row=0, column=1, sticky="ew")
        ttk.Label(
            summary,
            textvariable=self._achievement_points_var,
            font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=2, sticky="e", padx=(12, 0))

        style = ttk.Style(self.root)
        style.configure(
            "Achievement.Horizontal.TProgressbar",
            troughcolor="#e1e6ed",
            background="#7b93bd",
        )
        style.configure(
            "AchievementUnlocked.Horizontal.TProgressbar",
            troughcolor="#dce9df",
            background="#63a977",
        )

        notebook = ttk.Notebook(page)
        notebook.grid(row=2, column=0, sticky="nsew")
        self._achievement_notebook = notebook
        self._achievement_category_frames = {}
        for category in ACHIEVEMENT_CATEGORIES:
            tab = ttk.Frame(notebook)
            tab.columnconfigure(0, weight=1)
            tab.rowconfigure(0, weight=1)
            notebook.add(tab, text=category)

            canvas = tk.Canvas(
                tab,
                background="#f5f7fa",
                highlightthickness=0,
                borderwidth=0,
            )
            scrollbar = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=scrollbar.set)
            canvas.grid(row=0, column=0, sticky="nsew")
            scrollbar.grid(row=0, column=1, sticky="ns")

            cards = tk.Frame(canvas, background="#f5f7fa", padx=8, pady=8)
            cards.columnconfigure(0, weight=1, uniform="achievement_card")
            cards.columnconfigure(1, weight=1, uniform="achievement_card")
            window_id = canvas.create_window((0, 0), window=cards, anchor="nw")
            cards.bind(
                "<Configure>",
                lambda _event, current_canvas=canvas: current_canvas.configure(
                    scrollregion=current_canvas.bbox("all")
                ),
            )
            canvas.bind(
                "<Configure>",
                lambda event, current_canvas=canvas, current_window=window_id: current_canvas.itemconfigure(
                    current_window, width=event.width
                ),
            )
            self._achievement_category_frames[category] = cards

        self._last_achievement_signature = None
        self._refresh_achievements_page(force=True)

    def _refresh_achievements_page(self, force=False):
        self.game.achievements.evaluate(self.game)
        statuses = self.game.achievements.statuses(self.game)
        signature = tuple(
            (status.definition.id, round(status.value, 6), status.unlocked_day)
            for status in statuses
        )
        if not force and signature == self._last_achievement_signature:
            return
        self._last_achievement_signature = signature

        unlocked = [status for status in statuses if status.unlocked]
        earned_points = sum(status.definition.points for status in unlocked)
        total_points = sum(status.definition.points for status in statuses)
        completion = 100.0 * len(unlocked) / len(statuses) if statuses else 0.0
        self._achievement_summary_var.set(
            f"{len(unlocked)} / {len(statuses)} achievements unlocked"
        )
        self._achievement_points_var.set(f"{earned_points} / {total_points} points")
        self._achievement_overall_bar["value"] = completion

        for category_index, category in enumerate(ACHIEVEMENT_CATEGORIES):
            category_statuses = [
                status for status in statuses if status.definition.category == category
            ]
            category_unlocked = sum(status.unlocked for status in category_statuses)
            self._achievement_notebook.tab(
                category_index,
                text=f"{category}  {category_unlocked}/{len(category_statuses)}",
            )
            cards = self._achievement_category_frames[category]
            for child in cards.winfo_children():
                child.destroy()
            for index, status in enumerate(category_statuses):
                self._build_achievement_card(cards, index, status)

    def _build_achievement_card(self, parent, index, status):
        unlocked = status.unlocked
        background = "#edf7f0" if unlocked else "#ffffff"
        border = "#82b993" if unlocked else "#d9dfe7"
        card = tk.Frame(
            parent,
            background=background,
            highlightbackground=border,
            highlightthickness=1,
            padx=12,
            pady=9,
        )
        card.grid(
            row=index // 2,
            column=index % 2,
            sticky="nsew",
            padx=(0 if index % 2 == 0 else 5, 0),
            pady=(0, 8),
        )
        card.columnconfigure(0, weight=1)

        title = status.definition.title
        state_text = (
            f"Unlocked on day {status.unlocked_day}"
            if unlocked
            else f"{status.definition.points} pts"
        )
        tk.Label(
            card,
            text=title,
            background=background,
            foreground="#245c35" if unlocked else "#263445",
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")
        tk.Label(
            card,
            text=state_text,
            background=background,
            foreground="#4f8a61" if unlocked else "#7a8796",
            font=("Segoe UI", 9, "bold"),
            anchor="e",
        ).grid(row=0, column=1, sticky="e", padx=(8, 0))
        tk.Label(
            card,
            text=status.definition.description,
            background=background,
            foreground="#5d6875",
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            wraplength=390,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 8))

        progress = ttk.Progressbar(
            card,
            orient="horizontal",
            mode="determinate",
            maximum=100,
            value=status.percent,
            style=(
                "AchievementUnlocked.Horizontal.TProgressbar"
                if unlocked else "Achievement.Horizontal.TProgressbar"
            ),
        )
        progress.grid(row=2, column=0, sticky="ew")
        tk.Label(
            card,
            text=self._format_achievement_progress(status),
            background=background,
            foreground="#52606d",
            font=("Segoe UI", 8),
            anchor="e",
        ).grid(row=2, column=1, sticky="e", padx=(10, 0))

    @staticmethod
    def _format_achievement_progress(status):
        metric = status.definition.metric
        value = min(status.value, status.definition.target)
        target = status.definition.target
        if metric in {"profit", "portfolio_value", "trade_notional", "biggest_trade", "savings", "fees", "slippage"}:
            return f"${value:,.0f} / ${target:,.0f}"
        if metric in {"return_pct", "max_ownership"}:
            return f"{value:,.2f}% / {target:,.2f}%"
        return f"{value:,.0f} / {target:,.0f}"

    def _build_rivals_page(self):
        page = ttk.Frame(self.container, padding=10)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)
        self.pages["rivals"] = page

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(header, text="Rivals", font=("Segoe UI", 15, "bold")).pack(side="left")
        ttk.Label(
            header,
            text="Same cash, same market, same trading costs",
            foreground="#66717f",
        ).pack(side="left", padx=(12, 0))
        ttk.Button(header, text="Dashboard", command=lambda: self._show("dashboard")).pack(side="right")
        ttk.Button(
            header,
            text="Refresh",
            command=lambda: self._refresh_rivals_page(force=True),
        ).pack(side="right", padx=(0, 6))

        profiles = ttk.Frame(page)
        profiles.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        for column in range(3):
            profiles.columnconfigure(column, weight=1, uniform="rival_profile")
        for column, opponent in enumerate(self.game.opponents.opponents):
            card = tk.Frame(
                profiles,
                background="#f4f6f8",
                highlightbackground=opponent.color,
                highlightthickness=2,
                padx=12,
                pady=9,
            )
            card.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 5, 0))
            tk.Label(
                card,
                text=opponent.name,
                background="#f4f6f8",
                foreground="#263445",
                font=("Segoe UI", 10, "bold"),
            ).pack(anchor="w")
            tk.Label(
                card,
                text=opponent.strategy,
                background="#f4f6f8",
                foreground=opponent.color,
                font=("Segoe UI", 9, "bold"),
            ).pack(anchor="w", pady=(1, 4))
            tk.Label(
                card,
                text=opponent.description,
                background="#f4f6f8",
                foreground="#66717f",
                font=("Segoe UI", 8),
                justify="left",
                wraplength=280,
            ).pack(anchor="w")

        self._rivals_summary_var = tk.StringVar(value="Competition starts on the first market day")
        ttk.Label(
            page,
            textvariable=self._rivals_summary_var,
            font=("Segoe UI", 10, "bold"),
        ).grid(row=2, column=0, sticky="w", pady=(0, 6))

        body = ttk.Panedwindow(page, orient="vertical")
        body.grid(row=3, column=0, sticky="nsew")
        ranking_frame = ttk.Frame(body)
        ranking_frame.columnconfigure(0, weight=1)
        ranking_frame.rowconfigure(0, weight=1)
        body.add(ranking_frame, weight=3)

        columns = (
            "rank", "name", "strategy", "path", "upgrades",
            "value", "return", "cash", "positions", "today"
        )
        self._rivals_tv = ttk.Treeview(
            ranking_frame, columns=columns, show="headings", height=8, selectmode="browse"
        )
        headings = {
            "rank": "Rank",
            "name": "Competitor",
            "strategy": "Style",
            "path": "Progression path",
            "upgrades": "Upgrades",
            "value": "Portfolio value",
            "return": "Return",
            "cash": "Cash",
            "positions": "Positions",
            "today": "Trades today",
        }
        widths = {
            "rank": 50, "name": 145, "strategy": 90, "path": 120,
            "upgrades": 65, "value": 125, "return": 80, "cash": 105,
            "positions": 65, "today": 75,
        }
        for column in columns:
            self._rivals_tv.heading(column, text=headings[column])
            self._rivals_tv.column(
                column,
                width=widths[column],
                minwidth=50,
                anchor="center",
                stretch=(column in {"name", "value", "cash"}),
            )
        scrollbar = ttk.Scrollbar(ranking_frame, orient="vertical", command=self._rivals_tv.yview)
        self._rivals_tv.configure(yscrollcommand=scrollbar.set)
        self._rivals_tv.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self._rivals_tv.tag_configure("player", foreground="#237a3b")
        self._rivals_tv.tag_configure("leader", background="#eef4fb")
        self._rivals_tv.bind("<<TreeviewSelect>>", self._on_rival_selected)

        activity = ttk.LabelFrame(body, text="Selected competitor — recent activity", padding=8)
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(2, weight=1)
        body.add(activity, weight=2)
        self._rival_progress_canvas = tk.Canvas(
            activity, height=82, background="#101a22", highlightthickness=0,
        )
        rival_progress_scroll = ttk.Scrollbar(
            activity, orient="horizontal", command=self._rival_progress_canvas.xview
        )
        self._rival_progress_canvas.configure(
            xscrollcommand=rival_progress_scroll.set,
            scrollregion=(0, 0, 1500, 82),
        )
        self._rival_progress_canvas.bind(
            "<MouseWheel>",
            lambda event: self._scroll_canvas_with_mouse(
                event, self._rival_progress_canvas, horizontal=True
            ),
        )
        self._rival_progress_canvas.bind(
            "<Button-4>",
            lambda event: self._scroll_canvas_linux(
                event, self._rival_progress_canvas, horizontal=True, direction=-1
            ),
        )
        self._rival_progress_canvas.bind(
            "<Button-5>",
            lambda event: self._scroll_canvas_linux(
                event, self._rival_progress_canvas, horizontal=True, direction=1
            ),
        )
        self._rival_progress_canvas.grid(row=0, column=0, sticky="ew")
        rival_progress_scroll.grid(row=1, column=0, sticky="ew", pady=(0, 5))
        self._rival_activity_var = tk.StringVar(value="Select a rival to inspect their decisions.")
        ttk.Label(
            activity,
            textvariable=self._rival_activity_var,
            justify="left",
            anchor="nw",
            wraplength=900,
        ).grid(row=2, column=0, sticky="nsew")

        self._last_rivals_signature = None
        self._refresh_rivals_page(force=True)

    def _refresh_rivals_page(self, force=False):
        rows = self.game.opponents.leaderboard(
            self.game.market, self.game.portfolio, self.game.player_name
        )
        signature = tuple(
            (
                row["id"], row["rank"], round(row["value"], 2),
                round(row["return_pct"], 2), row["positions"], row["actions_today"],
                row["last_action"],
                row.get("specialization"), row.get("upgrades", 0),
            )
            for row in rows
        )
        if not force and signature == self._last_rivals_signature:
            return
        self._last_rivals_signature = signature
        selected = self._rivals_tv.selection()
        selected_id = selected[0] if selected else None
        self._rivals_tv.delete(*self._rivals_tv.get_children())
        for row in rows:
            tags = []
            if row["id"] == "player":
                tags.append("player")
            if row["rank"] == 1:
                tags.append("leader")
            self._rivals_tv.insert(
                "",
                "end",
                iid=row["id"],
                values=(
                    f"#{row['rank']}", row["name"], row["strategy"],
                    row.get("specialization") or "Not chosen",
                    row.get("upgrades", 0) if row["id"] != "player" else "—",
                    f"${row['value']:,.2f}", f"{row['return_pct']:+.2f}%",
                    f"${row['cash']:,.2f}", row["positions"],
                    f"{row['actions_today']} / 3" if row["id"] != "player" else "—",
                ),
                tags=tuple(tags),
            )
        leader = rows[0]
        player = next(row for row in rows if row["id"] == "player")
        self._rivals_summary_var.set(
            f"Day {self.game.market.day}   |   Leader: {leader['name']} "
            f"(${leader['value']:,.2f})   |   Your rank: #{player['rank']} of {len(rows)}"
        )
        if selected_id and self._rivals_tv.exists(selected_id):
            self._rivals_tv.selection_set(selected_id)
        elif rows:
            self._rivals_tv.selection_set(rows[0]["id"])
        self._on_rival_selected()

    def _on_rival_selected(self, _event=None):
        if not hasattr(self, "_rivals_tv"):
            return
        selection = self._rivals_tv.selection()
        if not selection:
            return
        identifier = selection[0]
        if identifier == "player":
            self._rival_progress_canvas.delete("all")
            self._rival_progress_canvas.create_text(
                12, 40, anchor="w", fill="#d9e2e8",
                text="Your complete tree is available on the PROGRESSION page.",
                font=("Segoe UI", 10, "bold"),
            )
            self._rival_activity_var.set(
                "You — Player\nYour trades remain visible in LAST TRADES. Rival activity never "
                "changes your achievements and uses no information unavailable to you."
            )
            return
        opponent = next(
            (item for item in self.game.opponents.opponents if item.id == identifier), None
        )
        if opponent is None:
            return
        self._draw_rival_progression(opponent)
        recent = opponent.action_log[-5:]
        activity = "\n".join(reversed(recent)) if recent else "No decision recorded yet."
        target = self.game.opponents.progression_target(opponent)
        status = self.game.opponents.progression_status(opponent, self.game.market)
        if target is None:
            next_step = "Tree complete."
        else:
            reasons = status["reasons"] if status else []
            next_step = f"Next: {target.title} (${target.price:,.0f})"
            if reasons:
                next_step += " — " + "; ".join(reasons[:3])
            else:
                evaluation = self.game.opponents.last_upgrade_evaluations.get(
                    opponent.id
                )
                if not evaluation or evaluation.get("upgrade_id") != target.id:
                    evaluation = self.game.opponents.evaluate_upgrade(
                        opponent, self.game.market, target
                    )
                decision = "BUY" if evaluation["worth_buying"] else "WAIT"
                next_step += (
                    f" — utility ${evaluation['estimated_value']:,.0f} / "
                    f"required ${evaluation['required_value']:,.0f}: {decision}"
                )
        reserve = self.game.opponents.UPGRADE_CASH_RESERVE[opponent.strategy]
        self._rival_activity_var.set(
            f"{opponent.name} — {opponent.strategy} — "
            f"{opponent.progression.specialization or 'specialization pending'}\n"
            f"{opponent.description}\nUpgrade policy: buys only above 125% estimated value, "
            f"then keeps the greater of 10% of starting capital or "
            f"{reserve:.0%} of current value in cash. "
            f"{next_step}\n\n{activity}"
        )

    def _draw_rival_progression(self, opponent):
        canvas = self._rival_progress_canvas
        canvas.delete("all")
        branch = (
            opponent.progression.specialization
            or self.game.opponents.SPECIALIZATIONS[opponent.strategy]
        )
        nodes = tuple(TRUNK) + tuple(BRANCH_NODES[branch])
        node_width, gap, start_x = 102, 12, 12
        canvas.configure(scrollregion=(0, 0, start_x + len(nodes) * (node_width + gap), 82))
        for index, node in enumerate(nodes):
            x1 = start_x + index * (node_width + gap)
            x2 = x1 + node_width
            if index:
                canvas.create_line(x1 - gap, 41, x1, 41, fill="#526675", width=2)
            status = self.game.opponents.progression_node_status(
                opponent, self.game.market, node.id
            )
            revealed = opponent.progression.is_revealed(node.id)
            if not revealed:
                fill, outline = "#171e24", "#35414b"
            elif status["state"] == "purchased":
                fill, outline = "#1f7753", "#7ee2ac"
            elif status["state"] == "available":
                fill, outline = "#8c6420", "#ffd36b"
            else:
                fill, outline = "#26343e", "#526675"
            tag = f"rival-upgrade:{opponent.id}:{node.id}"
            canvas.create_rectangle(
                x1, 12, x2, 70, fill=fill, outline=outline, width=2,
                tags=(tag,),
            )
            canvas.create_text(
                (x1 + x2) / 2, 31, text=node.id if revealed else "?", fill="#ffffff",
                font=("Segoe UI", 9, "bold"), tags=(tag,),
            )
            canvas.create_text(
                (x1 + x2) / 2, 52, text=node.title if revealed else "???", fill="#d9e2e8",
                font=("Segoe UI", 7), width=node_width - 8, tags=(tag,),
            )
            if revealed:
                canvas.tag_bind(
                    tag, "<Button-1>",
                    lambda _event, current=opponent, node_id=node.id:
                        self._show_rival_upgrade_details(current, node_id),
                )
                canvas.tag_bind(
                    tag, "<Enter>", lambda _event: canvas.configure(cursor="hand2")
                )
                canvas.tag_bind(
                    tag, "<Leave>", lambda _event: canvas.configure(cursor="")
                )

    def _show_rival_upgrade_details(self, opponent, node_id):
        node = UPGRADE_BY_ID[node_id]
        status = self.game.opponents.progression_node_status(
            opponent, self.game.market, node_id
        )
        comparison = self._format_upgrade_effect_comparison(
            opponent.progression, node, status["state"] == "purchased"
        )
        if status["state"] == "purchased":
            conditions = f"Purchased on day {opponent.progression.purchased_days[node_id]}."
        elif status["reasons"]:
            conditions = "Still required:\n" + "\n".join(
                f"• {reason}" for reason in status["reasons"]
            )
        else:
            evaluation = self.game.opponents.evaluate_upgrade(
                opponent, self.game.market, node
            )
            decision = "BUY" if evaluation["worth_buying"] else "WAIT"
            component_text = ", ".join(
                f"{name.replace('_', ' ')} ${value:,.0f}"
                for name, value in evaluation["components"].items()
            ) or "no measurable benefit"
            conditions = (
                f"Strategic evaluation: {decision}\n"
                f"Estimated value ${evaluation['estimated_value']:,.0f} over "
                f"{evaluation.get('horizon_days', 0)} days; required value "
                f"${evaluation['required_value']:,.0f}.\n"
                f"Components: {component_text}."
            )
        messagebox.showinfo(
            f"{opponent.name} — {node.title}",
            f"{node.branch} / tier {node.tier} — {status['state'].upper()}\n\n"
            f"{node.description}\n\n{node.effect}\n{comparison}\n\n{conditions}",
            parent=self.root,
        )

    def _build_casino_page(self):
        background = "#081b17"
        card_background = "#102a23"
        gold = "#e2b857"
        muted = "#a8bdb5"
        page = tk.Frame(self.container, background=background, padx=12, pady=10)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        self.pages["casino"] = page
        self._casino_busy = False
        self._casino_action_buttons = []
        self._blackjack_buttons = {}
        self._casino_result_vars = {}
        self._casino_result_labels = {}
        self._casino_visual_canvases = {}
        self._casino_animation_boost = 1.0

        header = tk.Frame(page, background=background)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header.columnconfigure(1, weight=1)
        tk.Label(
            header,
            text="THE MILLIONAIRE'S LOUNGE",
            background=background,
            foreground=gold,
            font=("Segoe UI", 18, "bold"),
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            header,
            text="Six games · RTP 105% · max $100/game · $500 and 20 games/day",
            background=background,
            foreground=muted,
            font=("Segoe UI", 9),
        ).grid(row=1, column=0, sticky="w")
        self._casino_cash_var = tk.StringVar(value="CASH  $0.00")
        tk.Label(
            header,
            textvariable=self._casino_cash_var,
            background=background,
            foreground="#f7f0d2",
            font=("Segoe UI", 14, "bold"),
        ).grid(row=0, column=1, rowspan=2, sticky="e", padx=(10, 18))
        ttk.Button(
            header,
            text="Dashboard",
            command=lambda: self._show("dashboard"),
        ).grid(row=0, column=2, rowspan=2, sticky="e")

        controls = tk.Frame(
            page,
            background="#0d241e",
            highlightbackground="#315047",
            highlightthickness=1,
            padx=10,
            pady=7,
        )
        controls.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        controls.columnconfigure(11, weight=1)
        tk.Label(
            controls, text="WAGER", background="#0d241e", foreground=gold,
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=0, padx=(0, 6))
        self._casino_stake_var = tk.StringVar(value="25")
        tk.Entry(
            controls,
            textvariable=self._casino_stake_var,
            width=12,
            justify="center",
            background="#f6f1df",
            foreground="#14241f",
            relief="flat",
            font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=1, ipady=4, padx=(0, 8))
        for column, amount in enumerate((10, 25, 50, 100), start=2):
            tk.Button(
                controls,
                text=f"${amount}",
                command=lambda value=amount: self._casino_stake_var.set(str(value)),
                background="#183a31",
                foreground="#f5e4ad",
                activebackground="#285847",
                activeforeground="white",
                relief="flat",
                padx=10,
                cursor="hand2",
            ).grid(row=0, column=column, padx=2)
        tk.Button(
            controls,
            text="MAX $100",
            command=self._set_casino_percentage_stake,
            background="#76551b",
            foreground="white",
            activebackground="#9a7428",
            activeforeground="white",
            relief="flat",
            padx=12,
            cursor="hand2",
        ).grid(row=0, column=6, padx=(6, 2))
        tk.Label(
            controls, text="SPEED", background="#0d241e", foreground=gold,
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=7, padx=(12, 4))
        self._casino_speed_var = tk.StringVar(value="Cinematic")
        speed_box = ttk.Combobox(
            controls,
            textvariable=self._casino_speed_var,
            values=("Cinematic", "Normal", "Fast", "Turbo"),
            state="readonly",
            width=10,
        )
        speed_box.grid(row=0, column=8, padx=2)
        tk.Button(
            controls,
            text="ACCELERATE",
            command=self._accelerate_casino_animation,
            background="#285847",
            foreground="white",
            activebackground="#3d8068",
            activeforeground="white",
            relief="flat",
            padx=9,
            cursor="hand2",
        ).grid(row=0, column=9, padx=(3, 8))
        self._casino_stats_var = tk.StringVar(value="No games played yet")
        tk.Label(
            controls,
            textvariable=self._casino_stats_var,
            background="#0d241e",
            foreground=muted,
            font=("Segoe UI", 9),
        ).grid(row=0, column=11, sticky="e")

        games = tk.Frame(page, background=background)
        games.grid(row=2, column=0, sticky="nsew")
        for column in range(3):
            games.columnconfigure(column, weight=1, uniform="casino_game")
        for row in range(2):
            games.rowconfigure(row, weight=1, uniform="casino_game")

        definitions = (
            (
                "roulette", "ROULETTE", "0  ·  7  ·  21  ·  32", "#c94a4a",
                "European wheel: 37 pockets. Full inside and outside betting table.",
                (("OPEN TABLE", "__table__"),),
            ),
            (
                "slots", "LUCKY SLOTS", "7  |  ◆  |  ★", "#d19a38",
                "105% RTP. Pair 1.429x · regular triple 4.573x · jackpot chance 0.27%.",
                (("SPIN", ""),),
            ),
            (
                "dice", "DICE TABLE", "[ 5 ]   +   [ 3 ]", "#3b9b78",
                "105% RTP. Under/over: 41.67% at 2.52x; exactly 7: 16.67% at 6.30x.",
                (("UNDER 7", "under 7"), ("EXACTLY 7", "exactly 7"),
                 ("OVER 7", "over 7")),
            ),
            (
                "coin", "COIN FLIP", "HEADS   ◉   TAILS", "#5c83bd",
                "Heads or tails: 50.00% chance. A correct call returns 2.10x (105% RTP).",
                (("HEADS", "heads"), ("TAILS", "tails")),
            ),
            (
                "high_card", "HIGH CARD", "A ♠    VS    K ♦", "#925fb0",
                "Win 46.15% · tie 7.69%. A win returns 2.108x (105% RTP).",
                (("DRAW CARDS", ""),),
            ),
            (
                "blackjack", "BLACKJACK", "A ♠   +   10 ♥", "#287a67",
                "Natural: 4.83% at 2.60x. Other wins pay 2.10x; live odds appear after deal.",
                (("DEAL", "deal"), ("HIT", "hit"), ("STAND", "stand"),
                 ("DOUBLE", "double")),
            ),
        )
        for index, definition in enumerate(definitions):
            self._build_casino_game_card(
                games,
                index // 3,
                index % 3,
                *definition,
                card_background=card_background,
                gold=gold,
                muted=muted,
            )

        history_card = tk.Frame(
            games,
            background=card_background,
            highlightbackground="#315047",
            highlightthickness=1,
        )
        history_card.grid(
            row=2, column=0, columnspan=3, sticky="nsew", padx=4, pady=4
        )
        tk.Label(
            history_card,
            text="RECENT PLAYS",
            background=card_background,
            foreground=gold,
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", padx=12, pady=(10, 5))
        self._casino_history_list = tk.Listbox(
            history_card,
            background="#0b211b",
            foreground="#d9e5df",
            selectbackground="#285847",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=("Consolas", 9),
            activestyle="none",
            height=4,
        )
        self._casino_history_list.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._refresh_casino_page()

    def _build_casino_game_card(
        self, parent, row, column, key, title, visual, accent, description, actions,
        card_background, gold, muted,
    ):
        card = tk.Frame(
            parent,
            background=card_background,
            highlightbackground="#315047",
            highlightthickness=1,
        )
        card.grid(row=row, column=column, sticky="nsew", padx=4, pady=4)
        card.columnconfigure(0, weight=1)
        tk.Frame(card, height=4, background=accent).grid(row=0, column=0, sticky="ew")
        tk.Label(
            card, text=title, background=card_background, foreground=gold,
            font=("Segoe UI", 11, "bold"),
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(8, 0))
        visual_canvas = tk.Canvas(
            card, height=72, background=card_background,
            highlightthickness=0, borderwidth=0,
        )
        visual_canvas.grid(row=2, column=0, sticky="ew", padx=8, pady=(4, 0))
        self._casino_visual_canvases[key] = visual_canvas
        result_var = tk.StringVar(value=visual)
        result_label = tk.Label(
            card,
            textvariable=result_var,
            background=card_background,
            foreground="white",
            font=("Segoe UI", 9, "bold"),
            justify="center",
            wraplength=300,
        )
        result_label.grid(row=3, column=0, sticky="ew", padx=10, pady=(1, 2))
        self._casino_result_vars[key] = result_var
        self._casino_result_labels[key] = result_label
        tk.Label(
            card,
            text=description,
            background=card_background,
            foreground=muted,
            font=("Segoe UI", 8),
            justify="center",
            wraplength=300,
        ).grid(row=4, column=0, sticky="n", padx=10, pady=(1, 5))
        action_frame = tk.Frame(card, background=card_background)
        action_frame.grid(row=5, column=0, sticky="ew", padx=8, pady=(0, 9))
        action_columns = min(4, len(actions))
        for action_column in range(action_columns):
            action_frame.columnconfigure(action_column, weight=1)
        for index, (label, choice) in enumerate(actions):
            button_background = accent
            if key == "roulette" and choice == "black":
                button_background = "#252c2a"
            elif key == "roulette" and choice == "zero":
                button_background = "#27865c"
            button = tk.Button(
                action_frame,
                text=label,
                command=lambda game=key, selected=choice: (
                    self._open_roulette_table()
                    if selected == "__table__"
                    else self._start_casino_play(game, selected)
                ),
                background=button_background,
                foreground="white",
                activebackground="#d7bd73",
                activeforeground="#10231d",
                disabledforeground="#82958e",
                relief="flat",
                borderwidth=0,
                font=("Segoe UI", 8, "bold"),
                padx=4,
                pady=3,
                cursor="hand2",
            )
            button.grid(
                row=index // action_columns,
                column=index % action_columns,
                sticky="ew",
                padx=2,
                pady=2,
            )
            self._casino_action_buttons.append(button)
            if key == "blackjack":
                self._blackjack_buttons[choice] = button
        self.root.after_idle(lambda game=key: self._draw_casino_idle_visual(game))

    def _casino_delay(self, milliseconds):
        factor = {
            "Cinematic": 1.0, "Normal": 0.68, "Fast": 0.38, "Turbo": 0.16,
        }.get(self._casino_speed_var.get(), 1.0)
        return max(35, int(milliseconds * factor / self._casino_animation_boost))

    def _accelerate_casino_animation(self):
        self._casino_animation_boost = min(8.0, self._casino_animation_boost * 1.8)

    def _animate_casino_sequence(self, steps, done, index=0):
        if index >= len(steps):
            done()
            return
        callback, delay = steps[index]
        callback()
        self.root.after(
            self._casino_delay(delay),
            lambda: self._animate_casino_sequence(steps, done, index + 1),
        )

    def _casino_canvas(self, game):
        canvas = self._casino_visual_canvases[game]
        canvas.delete("all")
        canvas.update_idletasks()
        return canvas, max(260, canvas.winfo_width()), max(68, canvas.winfo_height())

    def _draw_casino_idle_visual(self, game):
        if game not in getattr(self, "_casino_visual_canvases", {}):
            return
        if game == "slots":
            self._draw_slots(("CHERRY", "SEVEN", "BELL"))
        elif game == "dice":
            self._draw_dice(5, 3)
        elif game == "coin":
            self._draw_coin("heads", 1.0)
        elif game == "high_card":
            self._draw_card_table(game, [("A", "♠", True), ("K", "♦", True)])
        elif game == "blackjack":
            self._draw_card_table(game, [("A", "♠", True), ("10", "♥", True)])
        elif game == "roulette":
            canvas, width, height = self._casino_canvas(game)
            radius = min(30, height // 2 - 4)
            canvas.create_oval(
                width / 2 - radius, height / 2 - radius,
                width / 2 + radius, height / 2 + radius,
                fill="#7d191f", outline="#e2b857", width=3,
            )
            canvas.create_text(
                width / 2, height / 2, text="37", fill="white",
                font=("Segoe UI", 15, "bold"),
            )

    def _draw_coin(self, side, scale=1.0):
        canvas, width, height = self._casino_canvas("coin")
        radius = min(30, height // 2 - 4)
        half_width = max(3, radius * abs(scale))
        canvas.create_oval(
            width / 2 - half_width, height / 2 - radius,
            width / 2 + half_width, height / 2 + radius,
            fill="#d7ad3f", outline="#fff0a6", width=3,
        )
        if abs(scale) > 0.3:
            canvas.create_text(
                width / 2, height / 2,
                text="H" if side == "heads" else "T",
                fill="#4b3510", font=("Georgia", 18, "bold"),
            )

    def _draw_slots(self, reels, spinning=(False, False, False)):
        canvas, width, height = self._casino_canvas("slots")
        names = {"CHERRY": "●●", "LEMON": "◆", "BELL": "♟",
                 "DIAMOND": "♦", "SEVEN": "7"}
        colors = {"CHERRY": "#e95f68", "LEMON": "#f2d24b", "BELL": "#e2b857",
                  "DIAMOND": "#72d9ea", "SEVEN": "#f7eee0"}
        box_width, gap = min(72, (width - 40) / 3), 9
        start = width / 2 - (box_width * 3 + gap * 2) / 2
        for index, symbol in enumerate(reels):
            x = start + index * (box_width + gap)
            canvas.create_rectangle(
                x, 6, x + box_width, height - 6,
                fill="#f1ead7" if not spinning[index] else "#dacfb5",
                outline="#e2b857" if not spinning[index] else "#8a7440", width=2,
            )
            canvas.create_text(
                x + box_width / 2, height / 2,
                text=names.get(symbol, symbol), fill=colors.get(symbol, "#14241f"),
                font=("Segoe UI Symbol", 17, "bold"),
            )

    def _draw_dice(self, first, second):
        canvas, width, height = self._casino_canvas("dice")
        for offset, value in ((-42, first), (42, second)):
            cx, cy, size = width / 2 + offset, height / 2, 27
            canvas.create_rectangle(
                cx - size, cy - size, cx + size, cy + size,
                fill="#f3eee1", outline="#c7ae6c", width=2,
            )
            points = {
                1: ((0, 0),), 2: ((-1, -1), (1, 1)),
                3: ((-1, -1), (0, 0), (1, 1)),
                4: ((-1, -1), (1, -1), (-1, 1), (1, 1)),
                5: ((-1, -1), (1, -1), (0, 0), (-1, 1), (1, 1)),
                6: ((-1, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (1, 1)),
            }[value]
            for px, py in points:
                canvas.create_oval(
                    cx + px * 14 - 3, cy + py * 14 - 3,
                    cx + px * 14 + 3, cy + py * 14 + 3,
                    fill="#17251f", outline="",
                )

    @staticmethod
    def _card_suit(index, card):
        suits = ("♠", "♥", "♦", "♣")
        rank_value = {"A": 14, "K": 13, "Q": 12, "J": 11}.get(str(card), 0)
        return suits[(rank_value + index) % 4]

    def _draw_card_table(self, game, cards):
        canvas, width, height = self._casino_canvas(game)
        card_width, card_height, gap = 48, 62, 9
        total = len(cards) * card_width + max(0, len(cards) - 1) * gap
        start = max(4, (width - total) / 2)
        for index, (rank, suit, face_up) in enumerate(cards):
            x, y = start + index * (card_width + gap), 4
            canvas.create_rectangle(
                x, y, x + card_width, y + card_height,
                fill="#f7f2e7" if face_up else "#244d41",
                outline="#e2b857", width=2,
            )
            if face_up:
                color = "#c63d47" if suit in {"♥", "♦"} else "#16211d"
                canvas.create_text(
                    x + 8, y + 10, text=str(rank), fill=color,
                    font=("Georgia", 10, "bold"),
                )
                canvas.create_text(
                    x + card_width / 2, y + card_height / 2 + 5,
                    text=suit, fill=color, font=("Segoe UI Symbol", 19),
                )
            else:
                canvas.create_text(
                    x + card_width / 2, y + card_height / 2,
                    text="◆", fill="#e2b857", font=("Segoe UI Symbol", 17),
                )

    def _open_roulette_table(self):
        previous = getattr(self, "_roulette_window", None)
        if previous is not None and previous.winfo_exists():
            previous.lift()
            return
        window = tk.Toplevel(self.root)
        self._roulette_window = window
        window.title("European Roulette — Full Betting Table")
        window.geometry("1180x720")
        window.minsize(1040, 650)
        window.configure(background="#071a16")
        window.transient(self.root)
        window.protocol("WM_DELETE_WINDOW", self._close_roulette_table)
        window.columnconfigure(0, weight=4)
        window.columnconfigure(1, weight=6)
        window.rowconfigure(1, weight=1)

        title = tk.Frame(window, background="#071a16")
        title.grid(row=0, column=0, columnspan=2, sticky="ew", padx=16, pady=12)
        tk.Label(
            title, text="EUROPEAN ROULETTE", background="#071a16",
            foreground="#e2b857", font=("Segoe UI", 18, "bold"),
        ).pack(side="left")
        ttk.Combobox(
            title, textvariable=self._casino_speed_var,
            values=("Cinematic", "Normal", "Fast", "Turbo"),
            state="readonly", width=10,
        ).pack(side="left", padx=(18, 4))
        tk.Button(
            title, text="ACCELERATE", command=self._accelerate_casino_animation,
            background="#285847", foreground="white", relief="flat", padx=9,
        ).pack(side="left")
        self._roulette_cash_var = tk.StringVar(
            value=f"CASH  ${self.game.portfolio.cash:,.2f}"
        )
        tk.Label(
            title, textvariable=self._roulette_cash_var, background="#071a16",
            foreground="white", font=("Segoe UI", 12, "bold"),
        ).pack(side="right", padx=10)

        wheel_panel = tk.Frame(window, background="#0d2821", padx=12, pady=12)
        wheel_panel.grid(row=1, column=0, sticky="nsew", padx=(16, 6), pady=(0, 16))
        self._roulette_canvas = tk.Canvas(
            wheel_panel, width=430, height=430, background="#0d2821",
            highlightthickness=0,
        )
        self._roulette_canvas.pack(fill="x")
        self._roulette_result_var = tk.StringVar(
            value="Place one or several bets, then spin the wheel."
        )
        tk.Label(
            wheel_panel, textvariable=self._roulette_result_var,
            background="#0d2821", foreground="#f6df9b",
            font=("Segoe UI", 12, "bold"), wraplength=420, justify="center",
        ).pack(fill="x", pady=8)
        tk.Label(
            wheel_panel,
            text=("European wheel · 37 equally likely pockets\n"
                  "Straight 2.70% · Split 5.41% · Street/Trio 8.11% · "
                  "Corner 10.81% · Six line 16.22%\n"
                  "Dozen/column 32.43% · even-money bets 48.65% · payouts ×1.079"),
            background="#0d2821", foreground="#9fb9b0",
            font=("Segoe UI", 9), justify="center",
        ).pack(fill="x")
        self._draw_roulette_wheel(0.0, -math.pi / 2)

        table_panel = tk.Frame(window, background="#0d2821", padx=12, pady=12)
        table_panel.grid(row=1, column=1, sticky="nsew", padx=(6, 16), pady=(0, 16))
        table_panel.columnconfigure(0, weight=1)
        self._roulette_bets = []
        self._roulette_selection = []

        toolbar = tk.Frame(table_panel, background="#0d2821")
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        tk.Label(toolbar, text="CHIP $", background="#0d2821", foreground="#e2b857").pack(side="left")
        self._roulette_chip_var = tk.StringVar(value="10")
        tk.Entry(toolbar, textvariable=self._roulette_chip_var, width=8, justify="center").pack(side="left", padx=5)
        tk.Label(toolbar, text="INSIDE BET", background="#0d2821", foreground="#e2b857").pack(side="left", padx=(14, 4))
        self._roulette_mode_var = tk.StringVar(value="Straight (1 number)")
        ttk.Combobox(
            toolbar, textvariable=self._roulette_mode_var,
            values=(
                "Straight (1 number)", "Split (2 numbers)",
                "Street (3 numbers)", "Corner (4 numbers)",
                "Six Line (6 numbers)",
            ),
            state="readonly", width=20,
        ).pack(side="left")
        tk.Button(
            toolbar, text="CLEAR SELECTION", command=self._clear_roulette_selection,
            background="#28473e", foreground="white", relief="flat",
        ).pack(side="left", padx=5)

        number_table = tk.Frame(table_panel, background="#d8bb72", padx=2, pady=2)
        number_table.grid(row=1, column=0, sticky="ew")
        number_table.columnconfigure(0, weight=1)
        self._roulette_selection_var = tk.StringVar(value="Selection: none")
        self._roulette_number_buttons = {}
        zero = tk.Button(
            number_table, text="0", command=lambda: self._roulette_number_click(0),
            background="#27865c", foreground="white", relief="flat",
            font=("Segoe UI", 10, "bold"),
        )
        zero.grid(row=0, column=0, rowspan=3, sticky="nsew", padx=1, pady=1)
        for column in range(12):
            number_table.columnconfigure(column + 1, weight=1)
            for visual_row, add in enumerate((3, 2, 1)):
                number = column * 3 + add
                color = "#a92f39" if number in {
                    1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27,
                    30, 32, 34, 36,
                } else "#202725"
                tk.Button(
                    number_table, text=str(number),
                    command=lambda value=number: self._roulette_number_click(value),
                    background=color, foreground="white", activebackground="#d5b45e",
                    relief="flat", font=("Segoe UI", 9, "bold"), pady=7,
                ).grid(row=visual_row, column=column + 1, sticky="nsew", padx=1, pady=1)
                self._roulette_number_buttons[number] = number_table.grid_slaves(
                    row=visual_row, column=column + 1,
                )[0]

        number_table.columnconfigure(13, weight=2)
        for visual_row, column_number in enumerate((3, 2, 1)):
            numbers = list(range(column_number, 37, 3))
            label = f"BET FULL ROW\nCOLUMN {column_number}"
            row_button = tk.Button(
                number_table, text=label,
                command=lambda ns=numbers, col=column_number: self._add_roulette_bet(
                    "column", ns, f"Full row — Column {col}"
                ),
                background="#76551b", foreground="white",
                activebackground="#a57a27", activeforeground="white",
                relief="flat", font=("Segoe UI", 8, "bold"), padx=5,
            )
            row_button.grid(
                row=visual_row, column=13, sticky="nsew", padx=(3, 1), pady=1,
            )
            row_button.bind(
                "<Enter>",
                lambda _event, ns=numbers, col=column_number:
                    self._preview_roulette_full_row(ns, col),
            )
            row_button.bind(
                "<Leave>",
                lambda _event, ns=numbers: self._clear_roulette_row_preview(ns),
            )

        outside = tk.Frame(table_panel, background="#0d2821")
        outside.grid(row=2, column=0, sticky="ew", pady=7)
        outside_choices = (
            ("1st DOZEN (1–12)", "dozen", range(1, 13)),
            ("2nd DOZEN (13–24)", "dozen", range(13, 25)),
            ("3rd DOZEN (25–36)", "dozen", range(25, 37)),
            ("1–18", "low", range(1, 19)), ("EVEN", "even", range(2, 37, 2)),
            ("RED", "red", sorted({1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36})),
            ("BLACK", "black", [n for n in range(1, 37) if n not in {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}]),
            ("ODD", "odd", range(1, 37, 2)), ("19–36", "high", range(19, 37)),
        )
        for index, (label, kind, numbers) in enumerate(outside_choices):
            tk.Button(
                outside, text=label,
                command=lambda l=label, k=kind, ns=list(numbers): self._add_roulette_bet(k, ns, l),
                background="#28473e" if label not in {"RED", "BLACK"} else ("#a92f39" if label == "RED" else "#202725"),
                foreground="white", relief="flat", pady=4,
            ).grid(row=index // 6, column=index % 6, sticky="ew", padx=2, pady=2)
            outside.columnconfigure(index % 6, weight=1)

        specials = tk.Frame(table_panel, background="#0d2821")
        specials.grid(row=3, column=0, sticky="ew", pady=(0, 7))
        for index, (label, kind, numbers) in enumerate((
            ("TRIO 0-1-2", "trio", [0, 1, 2]),
            ("TRIO 0-2-3", "trio", [0, 2, 3]),
            ("FIRST FOUR 0-1-2-3", "first four", [0, 1, 2, 3]),
        )):
            tk.Button(
                specials, text=label,
                command=lambda l=label, k=kind, ns=numbers: self._add_roulette_bet(k, ns, l),
                background="#76551b", foreground="white", relief="flat", pady=4,
            ).grid(row=0, column=index, sticky="ew", padx=2)
            specials.columnconfigure(index, weight=1)

        tk.Label(
            table_panel, textvariable=self._roulette_selection_var,
            background="#0d2821", foreground="#b9ccc5", anchor="w",
        ).grid(row=4, column=0, sticky="ew")
        self._roulette_bet_list = tk.Listbox(
            table_panel, height=7, background="#071a16", foreground="#e8eee9",
            selectbackground="#285847", relief="flat", font=("Consolas", 9),
        )
        self._roulette_bet_list.grid(row=5, column=0, sticky="nsew", pady=5)
        table_panel.rowconfigure(5, weight=1)
        bottom = tk.Frame(table_panel, background="#0d2821")
        bottom.grid(row=6, column=0, sticky="ew")
        self._roulette_total_var = tk.StringVar(value="TOTAL WAGER  $0.00")
        tk.Label(
            bottom, textvariable=self._roulette_total_var,
            background="#0d2821", foreground="#f6df9b", font=("Segoe UI", 11, "bold"),
        ).pack(side="left")
        tk.Button(
            bottom, text="REMOVE", command=self._remove_roulette_bet,
            background="#5f3737", foreground="white", relief="flat", padx=10,
        ).pack(side="right", padx=3)
        tk.Button(
            bottom, text="CLEAR", command=self._clear_roulette_bets,
            background="#28473e", foreground="white", relief="flat", padx=10,
        ).pack(side="right", padx=3)
        self._roulette_spin_button = tk.Button(
            bottom, text="SPIN", command=self._spin_roulette_table,
            background="#c29334", foreground="#10231d", relief="flat",
            font=("Segoe UI", 10, "bold"), padx=22,
        )
        self._roulette_spin_button.pack(side="right", padx=3)

    def _close_roulette_table(self):
        pending = self.game.casino.pending_round
        if self._casino_busy and pending and pending.get("game") == "Roulette":
            messagebox.showinfo(
                "Roulette", "The ball is still moving. Wait for the result before closing.",
                parent=self._roulette_window,
            )
            return
        self._roulette_window.destroy()

    def _roulette_chip(self):
        try:
            amount = round(float(self._roulette_chip_var.get()), 2)
        except ValueError as exc:
            raise ValueError("Enter a valid roulette chip") from exc
        if amount < 1:
            raise ValueError("Minimum roulette chip is $1.00")
        return amount

    def _clear_roulette_selection(self):
        self._roulette_selection = []
        self._roulette_selection_var.set("Selection: none")

    def _roulette_number_click(self, number):
        mode = self._roulette_mode_var.get().split(" (", 1)[0].lower()
        if mode == "straight":
            self._add_roulette_bet("straight", [number], f"Straight {number}")
            return
        if number == 0:
            messagebox.showinfo("Roulette", "Use the Trio or First Four buttons for zero combinations.", parent=self._roulette_window)
            return
        row, column = (number - 1) // 3, (number - 1) % 3
        if mode == "street":
            numbers = [row * 3 + value for value in (1, 2, 3)]
            self._add_roulette_bet("street", numbers, f"Street {numbers[0]}-{numbers[-1]}")
            return
        if mode == "six line":
            first_row = min(row, 10)
            numbers = list(range(first_row * 3 + 1, first_row * 3 + 7))
            self._add_roulette_bet("six line", numbers, f"Six line {numbers[0]}-{numbers[-1]}")
            return
        needed = 2 if mode == "split" else 4
        if number not in self._roulette_selection:
            self._roulette_selection.append(number)
        self._roulette_selection_var.set(
            f"Selection: {' / '.join(map(str, self._roulette_selection))} ({mode.title()})"
        )
        if len(self._roulette_selection) < needed:
            return
        numbers = sorted(self._roulette_selection)
        self._clear_roulette_selection()
        if mode == "split":
            a, b = numbers
            adjacent = (abs(a - b) == 3) or ((a - 1) // 3 == (b - 1) // 3 and abs(a - b) == 1)
            if not adjacent:
                messagebox.showerror("Roulette", "A split needs two adjacent numbers.", parent=self._roulette_window)
                return
        else:
            coords = {((value - 1) // 3, (value - 1) % 3) for value in numbers}
            rows = {item[0] for item in coords}
            columns = {item[1] for item in coords}
            if len(rows) != 2 or len(columns) != 2:
                messagebox.showerror("Roulette", "A corner needs a 2 × 2 block of adjacent numbers.", parent=self._roulette_window)
                return
        self._add_roulette_bet(mode, numbers, f"{mode.title()} {'/'.join(map(str, numbers))}")

    def _preview_roulette_full_row(self, numbers, column_number):
        for number in numbers:
            button = self._roulette_number_buttons.get(number)
            if button is not None:
                button.configure(background="#d5b45e", foreground="#10231d")
        self._roulette_selection_var.set(
            f"Full row — Column {column_number}: 12 numbers · 32.43% chance"
        )

    def _clear_roulette_row_preview(self, numbers):
        red_numbers = {
            1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27,
            30, 32, 34, 36,
        }
        for number in numbers:
            button = self._roulette_number_buttons.get(number)
            if button is not None:
                button.configure(
                    background="#a92f39" if number in red_numbers else "#202725",
                    foreground="white",
                )
        if not self._roulette_selection:
            self._roulette_selection_var.set("Selection: none")

    def _add_roulette_bet(self, kind, numbers, label):
        try:
            amount = self._roulette_chip()
        except ValueError as exc:
            messagebox.showerror("Roulette", str(exc), parent=self._roulette_window)
            return
        bet = {"kind": kind, "numbers": list(numbers), "amount": amount, "label": label}
        self._roulette_bets.append(bet)
        probability = 100.0 * len(set(numbers)) / 37.0
        self._roulette_bet_list.insert("end", f"${amount:>8,.2f}  {label:<25}  {probability:5.2f}%")
        self._roulette_total_var.set(f"TOTAL WAGER  ${sum(b['amount'] for b in self._roulette_bets):,.2f}")

    def _remove_roulette_bet(self):
        selection = self._roulette_bet_list.curselection()
        if not selection:
            return
        index = selection[0]
        self._roulette_bets.pop(index)
        self._roulette_bet_list.delete(index)
        self._roulette_total_var.set(f"TOTAL WAGER  ${sum(b['amount'] for b in self._roulette_bets):,.2f}")

    def _clear_roulette_bets(self):
        self._roulette_bets.clear()
        self._roulette_bet_list.delete(0, "end")
        self._roulette_total_var.set("TOTAL WAGER  $0.00")

    def _draw_roulette_wheel(self, offset, ball_angle, winning=None):
        canvas = self._roulette_canvas
        canvas.delete("all")
        width = max(430, canvas.winfo_width())
        cx, cy, radius = width / 2, 215, 192
        order = (0,32,15,19,4,21,2,25,17,34,6,27,13,36,11,30,8,23,
                 10,5,24,16,33,1,20,14,31,9,22,18,29,7,28,12,35,3,26)
        step = 2 * math.pi / 37
        for index, number in enumerate(order):
            start = -math.pi / 2 + offset + index * step
            points = [cx, cy]
            for angle in (start, start + step):
                points.extend((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
            color = "#27865c" if number == 0 else ("#a92f39" if number in {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36} else "#18201e")
            canvas.create_polygon(points, fill=color, outline="#d2b45f", width=1)
            angle = start + step / 2
            canvas.create_text(
                cx + (radius - 22) * math.cos(angle),
                cy + (radius - 22) * math.sin(angle),
                text=str(number), fill="white", font=("Segoe UI", 7, "bold"),
                angle=-(angle * 180 / math.pi) - 90,
            )
        canvas.create_oval(cx - 125, cy - 125, cx + 125, cy + 125, fill="#0d2821", outline="#e2b857", width=4)
        canvas.create_oval(cx - 55, cy - 55, cx + 55, cy + 55, fill="#76551b", outline="#f1da91", width=3)
        canvas.create_text(cx, cy, text=str(winning) if winning is not None else "SPIN", fill="#fff1bd", font=("Segoe UI", 17, "bold"))
        ball_radius = radius - 7
        bx, by = cx + ball_radius * math.cos(ball_angle), cy + ball_radius * math.sin(ball_angle)
        canvas.create_oval(bx - 7, by - 7, bx + 7, by + 7, fill="white", outline="#b8b8b8", width=2)

    def _spin_roulette_table(self):
        if self._casino_busy:
            return
        try:
            outcome = self.game.start_roulette_round(self._roulette_bets)
            self._autosave()
        except Exception as exc:
            messagebox.showerror("Roulette", str(exc), parent=self._roulette_window)
            return
        self._casino_busy = True
        self._casino_animation_boost = 1.0
        self._roulette_spin_button.configure(state="disabled")
        self._animate_roulette_outcome(outcome)

    def _animate_roulette_outcome(self, outcome):
        target = int(outcome.details["number"])
        order = (0,32,15,19,4,21,2,25,17,34,6,27,13,36,11,30,8,23,
                 10,5,24,16,33,1,20,14,31,9,22,18,29,7,28,12,35,3,26)
        target_angle = -math.pi / 2 + (order.index(target) + 0.5) * 2 * math.pi / 37
        frames = 92

        def animate(frame=0):
            if frame >= frames:
                self._draw_roulette_wheel(0.0, target_angle, target)
                self._finish_roulette_table(outcome)
                return
            progress = frame / (frames - 1)
            easing = 1 - (1 - progress) ** 3
            wheel_offset = (1 - easing) * 10 * math.pi
            ball_angle = target_angle - (1 - easing) * 15 * math.pi
            self._draw_roulette_wheel(wheel_offset, ball_angle)
            self._roulette_result_var.set("THE WHEEL IS SPINNING…")
            self.root.after(self._casino_delay(85), lambda: animate(frame + 1))
        animate()

    def _finish_roulette_table(self, prepared_outcome):
        try:
            outcome = self.game.resolve_casino_round()
            headline = "WIN" if outcome.net > 0 else "PUSH" if outcome.net == 0 else "LOSS"
            self._roulette_result_var.set(
                f"{headline}  {outcome.net:+,.2f} — {outcome.result}\nPayout ${outcome.payout:,.2f}"
            )
            self._print_to_log(
                f"CASINO Roulette: wager ${outcome.wager:,.2f}, payout ${outcome.payout:,.2f} — {outcome.result}"
            )
            self._push_equity_point()
            self._clear_roulette_bets()
            self._refresh_casino_page()
            self._roulette_cash_var.set(f"CASH  ${self.game.portfolio.cash:,.2f}")
            self._autosave()
        except Exception as exc:
            messagebox.showerror("Roulette", str(exc), parent=self._roulette_window)
        finally:
            self._casino_busy = False
            self._casino_pending_resume_scheduled = False
            if self._roulette_window.winfo_exists():
                self._roulette_spin_button.configure(state="normal")

    def _resume_pending_casino_round(self):
        self._casino_pending_resume_scheduled = False
        pending = self.game.casino.pending_round
        if pending is None or self._casino_busy:
            return
        outcome = CasinoOutcome(**pending)
        game = {
            "Roulette": "roulette", "Slots": "slots", "Dice": "dice",
            "Coin Flip": "coin", "High Card": "high_card",
        }.get(outcome.game)
        if game is None:
            return
        self._casino_busy = True
        self._casino_animation_boost = 1.0
        for button in self._casino_action_buttons:
            button.configure(state="disabled")
        if game == "roulette":
            self._open_roulette_table()
            self._roulette_spin_button.configure(state="disabled")
            self._animate_roulette_outcome(outcome)
        else:
            self._casino_result_vars[game].set("SAVED ROUND — RESUMING REVEAL")
            self._run_casino_visual(game, outcome)

    def _set_casino_percentage_stake(self):
        capital = self.game.portfolio.value(self.game.market)
        single_limit, _daily_limit = self.game.casino.wager_limits(capital)
        amount = min(
            single_limit,
            self.game.casino.daily_wager_remaining(
                self.game.market.day, capital
            ),
            self.game.portfolio.cash,
        )
        self._casino_stake_var.set(f"{max(0.0, round(amount, 2)):.2f}")

    def _casino_wager(self) -> float:
        try:
            wager = round(float(self._casino_stake_var.get()), 2)
        except ValueError as exc:
            raise ValueError("Enter a valid wager") from exc
        if wager < 1.0:
            raise ValueError("Minimum casino wager is $1.00")
        if wager > self.game.portfolio.cash + 1e-9:
            raise ValueError("You don't have enough cash for this wager")
        return wager

    def _start_casino_play(self, game, choice):
        if game == "blackjack":
            self._start_blackjack_action(choice)
            return
        if self._casino_busy:
            return
        try:
            wager = self._casino_wager()
        except ValueError as exc:
            messagebox.showerror("Casino", str(exc), parent=self.root)
            return
        try:
            outcome = self.game.start_casino_round(game, wager, choice)
            self._autosave()
        except Exception as exc:
            messagebox.showerror("Casino", str(exc), parent=self.root)
            return
        self._casino_busy = True
        self._casino_animation_boost = 1.0
        for button in self._casino_action_buttons:
            button.configure(state="disabled")
        label = self._casino_result_labels[game]
        label.configure(foreground="#f6df9b")
        self._run_casino_visual(game, outcome)

    def _run_casino_visual(self, game, outcome):
        details = outcome.details
        symbols = ("CHERRY", "LEMON", "BELL", "DIAMOND", "SEVEN")
        steps = []
        if game == "coin":
            for index in range(16):
                side = "heads" if index % 2 == 0 else "tails"
                scale = (0.18, 0.55, 1.0, 0.55)[index % 4]
                steps.append((lambda s=side, z=scale: self._draw_coin(s, z), 390 + index * 12))
            steps.append((lambda: self._draw_coin(details["side"], 1.0), 850))
        elif game == "slots":
            targets = tuple(details["reels"])
            for tick in range(20):
                reels = tuple(
                    targets[index] if tick >= 12 + index * 3
                    else symbols[(tick + index * 2) % len(symbols)]
                    for index in range(3)
                )
                spinning = tuple(tick < 12 + index * 3 for index in range(3))
                steps.append((lambda r=reels, s=spinning: self._draw_slots(r, s), 300))
            steps.append((lambda: self._draw_slots(targets), 800))
        elif game == "dice":
            first, second = details["dice"]
            for tick in range(11):
                left = first if tick >= 8 else tick % 6 + 1
                right = second if tick >= 10 else (tick * 3 + 1) % 6 + 1
                steps.append((lambda a=left, b=right: self._draw_dice(a, b), 390))
            steps.append((lambda: self._draw_dice(first, second), 750))
        elif game == "high_card":
            dealer = (details["dealer"], details["dealer_suit"], True)
            player = (details["player"], details["player_suit"], True)
            steps.extend([
                (lambda: self._draw_card_table("high_card", [("?", "", False)]), 900),
                (lambda: self._draw_card_table("high_card", [dealer]), 1300),
                (lambda: self._draw_card_table("high_card", [dealer, ("?", "", False)]), 1000),
                (lambda: self._draw_card_table("high_card", [dealer, player]), 1400),
            ])
        else:
            steps = [(lambda: None, 400)] * 5
        self._casino_result_vars[game].set("THE RESULT IS LOCKED — WATCH THE REVEAL")
        self._animate_casino_sequence(
            steps, lambda: self._finish_casino_play(game, outcome)
        )

    def _finish_casino_play(self, game, prepared_outcome):
        try:
            outcome = self.game.resolve_casino_round()
            if outcome.net > 0:
                headline = f"WIN  +${outcome.net:,.2f}"
                color = "#62d095"
            elif outcome.net == 0:
                headline = "PUSH — wager returned"
                color = "#f0cf77"
            else:
                headline = f"LOSS  -${abs(outcome.net):,.2f}"
                color = "#ed7777"
            self._casino_result_vars[game].set(f"{headline}\n{outcome.result}")
            self._casino_result_labels[game].configure(foreground=color)
            self._print_to_log(
                f"CASINO {outcome.game}: wager ${outcome.wager:,.2f}, "
                f"payout ${outcome.payout:,.2f} — {outcome.result}"
            )
            self._push_equity_point()
            self._refresh_casino_page()
            self._autosave()
            if self._is_slots_jackpot(outcome):
                self._show_jackpot_animation(outcome)
        except Exception as exc:
            self._casino_result_vars[game].set(str(exc))
            self._casino_result_labels[game].configure(foreground="#ed7777")
            messagebox.showerror("Casino", str(exc), parent=self.root)
        finally:
            self._casino_busy = False
            self._casino_pending_resume_scheduled = False
            for button in self._casino_action_buttons:
                button.configure(state="normal")
            self._refresh_blackjack_buttons()

    @staticmethod
    def _is_slots_jackpot(outcome):
        if outcome.game != "Slots":
            return False
        reels = [symbol.strip() for symbol in outcome.result.split("|")]
        return len(reels) == 3 and len(set(reels)) == 1 and reels[0] in {
            "DIAMOND", "SEVEN",
        }

    def _show_jackpot_animation(self, outcome):
        previous = getattr(self, "_jackpot_popup", None)
        if previous is not None and previous.winfo_exists():
            previous.destroy()

        popup = tk.Toplevel(self.root)
        self._jackpot_popup = popup
        popup.overrideredirect(True)
        popup.transient(self.root)
        popup.attributes("-topmost", True)
        width, height = 520, 250
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
        popup.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        canvas = tk.Canvas(
            popup,
            width=width,
            height=height,
            background="#160f24",
            highlightbackground="#f2c14e",
            highlightthickness=3,
            borderwidth=0,
        )
        canvas.pack(fill="both", expand=True)
        canvas.create_rectangle(
            12, 12, width - 12, height - 12,
            outline="#8a6821", width=1,
        )
        canvas.create_text(
            width / 2, 34,
            text="★  ★  ★",
            fill="#f7d978",
            font=("Segoe UI Symbol", 15, "bold"),
        )
        title = canvas.create_text(
            width / 2, 92,
            text="JACKPOT!",
            fill="#ffd966",
            font=("Segoe UI", 31, "bold"),
        )
        canvas.create_text(
            width / 2, 142,
            text=outcome.result,
            fill="#fff4c4",
            font=("Segoe UI", 14, "bold"),
        )
        canvas.create_text(
            width / 2, 180,
            text=f"PAYOUT  ${outcome.payout:,.2f}    ·    PROFIT  +${outcome.net:,.2f}",
            fill="#69d69b",
            font=("Segoe UI", 12, "bold"),
        )
        canvas.create_text(
            width / 2, 220,
            text="Click anywhere to collect",
            fill="#a99fc0",
            font=("Segoe UI", 9),
        )

        coins = []
        for index in range(34):
            coin_x = 18 + (index * 79) % (width - 36)
            coin_y = 10 + (index * 53) % (height - 20)
            radius = 4 + index % 4
            coin = canvas.create_oval(
                coin_x - radius,
                coin_y - radius,
                coin_x + radius,
                coin_y + radius,
                fill="#f2c14e" if index % 2 else "#fff0a6",
                outline="#9b7118",
                width=1,
            )
            canvas.tag_lower(coin, title)
            coins.append((coin, 3 + index % 5))

        state = {"frame": 0, "after_id": None}

        def close(_event=None):
            after_id = state.get("after_id")
            if after_id is not None:
                try:
                    popup.after_cancel(after_id)
                except Exception:
                    pass
            if popup.winfo_exists():
                popup.destroy()
            if getattr(self, "_jackpot_popup", None) is popup:
                self._jackpot_popup = None

        def animate():
            if not popup.winfo_exists():
                return
            frame = state["frame"]
            pulse = frame % 12
            font_size = 31 + min(pulse, 12 - pulse)
            color = ("#ffd966", "#fff1a8", "#f4bd3f")[frame % 3]
            canvas.itemconfigure(title, font=("Segoe UI", font_size, "bold"), fill=color)
            for index, (coin, speed) in enumerate(coins):
                canvas.move(coin, -1 if (frame + index) % 4 == 0 else 1, speed)
                coordinates = canvas.coords(coin)
                if coordinates and coordinates[1] > height:
                    delta = coordinates[1] + 20 + (index * 13) % 100
                    canvas.move(coin, 0, -delta)
            state["frame"] += 1
            if state["frame"] >= 54:
                close()
            else:
                state["after_id"] = popup.after(50, animate)

        popup.bind("<Button-1>", close)
        popup.bind("<Escape>", close)
        animate()

    def _start_blackjack_action(self, action):
        if self._casino_busy:
            return
        try:
            wager = self._casino_wager() if action == "deal" else None
            if action != "deal" and self.game.casino.blackjack_hand is None:
                raise ValueError("Deal a blackjack hand first")
        except ValueError as exc:
            messagebox.showerror("Blackjack", str(exc), parent=self.root)
            return
        try:
            if action == "deal":
                state = self.game.start_blackjack(wager)
            elif action == "hit":
                state = self.game.blackjack_hit()
            elif action == "stand":
                state = self.game.blackjack_stand()
            else:
                state = self.game.blackjack_double()
            self._autosave()
        except Exception as exc:
            self._casino_result_vars["blackjack"].set(str(exc))
            self._casino_result_labels["blackjack"].configure(foreground="#ed7777")
            messagebox.showerror("Blackjack", str(exc), parent=self.root)
            self._casino_busy = False
            self._refresh_blackjack_buttons()
            return
        self._casino_busy = True
        self._casino_animation_boost = 1.0
        for button in self._casino_action_buttons:
            button.configure(state="disabled")
        self._casino_result_labels["blackjack"].configure(foreground="#f6df9b")
        self._casino_result_vars["blackjack"].set("THE CARDS ARE BEING DEALT…")
        player_count = len(state["player_cards"])
        dealer_count = len(state["dealer_cards"])
        steps = [(lambda: self._draw_blackjack_cards([], []), 700)]
        if action == "deal":
            steps.extend([
                (lambda: self._draw_blackjack_cards([], state["dealer_cards"][:1]), 750),
                (lambda: self._draw_blackjack_cards(state["player_cards"][:1], state["dealer_cards"][:1]), 750),
                (lambda: self._draw_blackjack_cards(state["player_cards"][:1], state["dealer_cards"][:2]), 750),
                (lambda: self._draw_blackjack_cards(state["player_cards"][:2], state["dealer_cards"][:2]), 1000),
            ])
        elif action == "hit":
            for count in range(1, player_count + 1):
                steps.append((lambda n=count: self._draw_blackjack_cards(state["player_cards"][:n], state["dealer_cards"]), 620))
        else:
            steps.append((lambda: self._draw_blackjack_cards(state["player_cards"], state["dealer_cards"][:1] + ["?"]), 900))
            for count in range(2, dealer_count + 1):
                steps.append((lambda n=count: self._draw_blackjack_cards(state["player_cards"], state["dealer_cards"][:n]), 850))
        steps.append((lambda: self._draw_blackjack_cards(state["player_cards"], state["dealer_cards"]), 900))
        self._animate_casino_sequence(steps, lambda: self._finish_blackjack_reveal(state))

    def _draw_blackjack_cards(self, player_cards, dealer_cards):
        canvas, width, height = self._casino_canvas("blackjack")
        canvas.create_text(8, 18, text="D", fill="#e2b857", font=("Segoe UI", 8, "bold"))
        canvas.create_text(8, 52, text="Y", fill="#e2b857", font=("Segoe UI", 8, "bold"))

        def draw_row(cards, y):
            card_width, card_height, gap = 31, 28, 5
            start = 23
            for index, rank in enumerate(cards):
                x = start + index * (card_width + gap)
                face_up = rank != "?"
                canvas.create_rectangle(
                    x, y, x + card_width, y + card_height,
                    fill="#f7f2e7" if face_up else "#244d41",
                    outline="#e2b857", width=1,
                )
                if face_up:
                    suit = self._card_suit(index, rank)
                    color = "#c63d47" if suit in {"♥", "♦"} else "#16211d"
                    canvas.create_text(
                        x + card_width / 2, y + card_height / 2,
                        text=f"{rank}{suit}", fill=color,
                        font=("Segoe UI Symbol", 8, "bold"),
                    )
                else:
                    canvas.create_text(
                        x + card_width / 2, y + card_height / 2,
                        text="◆", fill="#e2b857", font=("Segoe UI Symbol", 10),
                    )
        draw_row(dealer_cards, 3)
        draw_row(player_cards, 38)

    def _finish_blackjack_reveal(self, state):
        try:
            text, color = self._blackjack_state_text(state)
            self._casino_result_vars["blackjack"].set(text)
            self._casino_result_labels["blackjack"].configure(foreground=color)
            self._print_to_log(f"BLACKJACK: {state['message']}")
            self._push_equity_point()
            self._refresh_casino_page()
        finally:
            self._casino_busy = False
            for button in self._casino_action_buttons:
                button.configure(state="normal")
            self._refresh_blackjack_buttons()

    @staticmethod
    def _blackjack_state_text(state):
        dealer = "  ".join(f"[{card}]" for card in state["dealer_cards"])
        player = "  ".join(f"[{card}]" for card in state["player_cards"])
        if state["active"]:
            text = (
                f"DEALER  {dealer}\nYOU  {player}  = {state['player_value']}\n"
                f"STAND win {state['stand_win_probability']:.2f}%  ·  "
                f"HIT bust {state['hit_bust_probability']:.2f}%\n"
                f"{state['message']}"
            )
            return text, "#f6df9b"
        if state["net"] > 0:
            headline, color = f"WIN +${state['net']:,.2f}", "#62d095"
        elif state["net"] == 0:
            headline, color = "PUSH", "#f0cf77"
        else:
            headline, color = f"LOSS -${abs(state['net']):,.2f}", "#ed7777"
        text = (
            f"{headline} · {state['message']}\n"
            f"YOU {player} = {state['player_value']}  |  "
            f"DEALER {dealer} = {state['dealer_value']}"
        )
        return text, color

    def _refresh_blackjack_buttons(self):
        if not self._blackjack_buttons:
            return
        if self._casino_busy:
            for button in self._blackjack_buttons.values():
                button.configure(state="disabled")
            return
        hand = self.game.casino.blackjack_hand
        active = hand is not None
        self._blackjack_buttons["deal"].configure(
            state="disabled" if active else "normal"
        )
        self._blackjack_buttons["hit"].configure(
            state="normal" if active else "disabled"
        )
        self._blackjack_buttons["stand"].configure(
            state="normal" if active else "disabled"
        )
        can_double = bool(
            active
            and len(hand["player"]) == 2
            and not hand["doubled"]
            and self.game.portfolio.cash + 1e-9 >= float(hand["wager"])
        )
        self._blackjack_buttons["double"].configure(
            state="normal" if can_double else "disabled"
        )

    def _refresh_casino_page(self):
        if not hasattr(self, "_casino_cash_var"):
            return
        casino = self.game.casino
        capital = self.game.portfolio.value(self.game.market)
        single_limit, daily_limit = casino.wager_limits(capital)
        self._casino_cash_var.set(f"CASH  ${self.game.portfolio.cash:,.2f}")
        net = casino.total_returned - casino.total_wagered
        self._casino_stats_var.set(
            f"Plays {casino.games_played}   ·   Wagered ${casino.total_wagered:,.2f}   ·   "
            f"Net {net:+,.2f}   ·   Today remaining "
            f"${casino.daily_wager_remaining(self.game.market.day, capital):,.2f}/"
            f"${daily_limit:,.0f} daily · ${single_limit:,.0f}/game · "
            f"{casino.daily_games_remaining(self.game.market.day)}/20 games"
        )
        self._casino_history_list.delete(0, "end")
        for record in reversed(casino.history[-10:]):
            result_net = float(record["payout"]) - float(record["wager"])
            self._casino_history_list.insert(
                "end",
                f"{record['game']:<10}  ${float(record['wager']):>7,.2f}  {result_net:+8.2f}",
            )
        if casino.blackjack_hand is not None:
            state = casino.blackjack_view("Saved hand — choose HIT, STAND or DOUBLE.")
            text, color = self._blackjack_state_text(state)
            self._casino_result_vars["blackjack"].set(text)
            self._casino_result_labels["blackjack"].configure(foreground=color)
            self._draw_blackjack_cards(state["player_cards"], state["dealer_cards"])
        if (
            casino.pending_round is not None
            and not self._casino_busy
            and getattr(self, "_current_page", None) == "casino"
            and not getattr(self, "_casino_pending_resume_scheduled", False)
        ):
            self._casino_pending_resume_scheduled = True
            self.root.after_idle(self._resume_pending_casino_round)
        self._refresh_blackjack_buttons()

    def _build_recovery_page(self):
        background = "#101925"
        card_color = "#182638"
        accent = "#66d1b3"
        page = tk.Frame(self.container, background=background, padx=16, pady=12)
        for column in range(3):
            page.columnconfigure(column, weight=1, uniform="recovery")
        page.rowconfigure(2, weight=1)
        self.pages["recovery"] = page
        self._recovery_click_active = False
        self._recovery_clicks = 0
        self._reaction_ready = False
        self._reaction_started_at = None
        self._reaction_generation = 0
        self._memory_answer = None

        header = tk.Frame(page, background=background)
        header.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        header.columnconfigure(1, weight=1)
        tk.Label(
            header, text="RECOVERY ARCADE", background=background,
            foreground=accent, font=("Segoe UI", 18, "bold"),
        ).grid(row=0, column=0, sticky="w")
        self._recovery_status_var = tk.StringVar()
        tk.Label(
            header, textvariable=self._recovery_status_var, background=background,
            foreground="#c8d8e7", font=("Segoe UI", 10),
        ).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Button(
            header, text="Dashboard", command=lambda: self._show("dashboard")
        ).grid(row=0, column=2, rowspan=2, sticky="e")

        tk.Label(
            page,
            text=(
                "Short skill games, no wager required. Reward limits adapt to your "
                "current wealth and equal one quarter of the casino limits."
            ),
            background=background, foreground="#8fa6ba", font=("Segoe UI", 9),
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))

        def make_card(column, title, subtitle):
            card = tk.Frame(
                page, background=card_color, highlightbackground="#334d67",
                highlightthickness=1, padx=14, pady=12,
            )
            card.grid(row=2, column=column, sticky="nsew", padx=5)
            card.columnconfigure(0, weight=1)
            tk.Label(
                card, text=title, background=card_color, foreground=accent,
                font=("Segoe UI", 13, "bold"),
            ).grid(row=0, column=0, sticky="w")
            tk.Label(
                card, text=subtitle, background=card_color, foreground="#91a9bc",
                justify="left", wraplength=280, font=("Segoe UI", 9),
            ).grid(row=1, column=0, sticky="ew", pady=(2, 14))
            return card

        clicker = make_card(
            0,
            "15-SECOND CLICKER",
            "Click quickly. Base reward: $0.25 per click, capped at $12.50.",
        )
        self._clicker_display_var = tk.StringVar(value="Ready")
        tk.Label(
            clicker, textvariable=self._clicker_display_var, background=card_color,
            foreground="white", font=("Segoe UI", 22, "bold"),
        ).grid(row=2, column=0, pady=12)
        self._clicker_action_btn = tk.Button(
            clicker, text="START", command=self._start_recovery_clicker,
            background="#287c68", foreground="white", relief="flat",
            font=("Segoe UI", 11, "bold"), pady=10, cursor="hand2",
        )
        self._clicker_action_btn.grid(row=3, column=0, sticky="ew")

        reaction = make_card(1, "REACTION DESK", "Wait for green, then click. Faster reactions earn up to $25 base.")
        self._reaction_display_var = tk.StringVar(value="Press START and wait")
        tk.Label(
            reaction, textvariable=self._reaction_display_var, background=card_color,
            foreground="white", font=("Segoe UI", 15, "bold"), wraplength=270,
        ).grid(row=2, column=0, pady=22)
        self._reaction_action_btn = tk.Button(
            reaction, text="START", command=self._start_recovery_reaction,
            background="#36658c", foreground="white", relief="flat",
            font=("Segoe UI", 11, "bold"), pady=10, cursor="hand2",
        )
        self._reaction_action_btn.grid(row=3, column=0, sticky="ew")

        memory = make_card(2, "MARKET MEMORY", "Memorize nine figures. Each correctly placed figure earns $5 base.")
        self._memory_display_var = tk.StringVar(value="—  —  —  —  —  —  —  —  —")
        tk.Label(
            memory, textvariable=self._memory_display_var, background=card_color,
            foreground="white", font=("Consolas", 17, "bold"),
        ).grid(row=2, column=0, pady=(12, 8))
        self._memory_entry_var = tk.StringVar()
        self._memory_entry = tk.Entry(
            memory, textvariable=self._memory_entry_var, justify="center",
            font=("Consolas", 14, "bold"), state="disabled",
        )
        self._memory_entry.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self._memory_action_btn = tk.Button(
            memory, text="SHOW SEQUENCE", command=self._start_recovery_memory,
            background="#7656a6", foreground="white", relief="flat",
            font=("Segoe UI", 10, "bold"), pady=9, cursor="hand2",
        )
        self._memory_action_btn.grid(row=4, column=0, sticky="ew")

        self._recovery_result_var = tk.StringVar(value="Complete a game to earn a small cash reward.")
        tk.Label(
            page, textvariable=self._recovery_result_var, background=background,
            foreground="#f0d889", font=("Segoe UI", 11, "bold"),
        ).grid(row=3, column=0, columnspan=3, pady=(12, 0))
        self._refresh_recovery_page()

    def _refresh_recovery_page(self):
        if not hasattr(self, "_recovery_status_var"):
            return
        status = self.game.recovery_status()
        ratio_text = "N/A" if not math.isfinite(status["ratio"]) else f"{status['ratio'] * 100:.1f}%"
        text = (
            f"Capital {ratio_text} · max ${status['per_game_cap']:,.2f}/game · "
            f"today ${status['remaining']:,.2f} / ${status['daily_cap']:,.2f} remaining"
        )
        self._recovery_status_var.set(text)
        state = "disabled" if status["remaining"] <= 0 else "normal"
        if not self._recovery_click_active:
            self._clicker_action_btn.configure(state=state)
        if self._reaction_started_at is None and not self._reaction_ready:
            self._reaction_action_btn.configure(state=state)
        if self._memory_answer is None:
            self._memory_action_btn.configure(state=state)

    def _pay_recovery_reward(self, game, base_reward, detail):
        try:
            paid = self.game.award_recovery_game(game, base_reward, detail)
            self._recovery_result_var.set(
                f"{game}: +${paid:,.2f} cash" if paid else f"{game}: daily reward limit reached"
            )
            self._push_equity_point()
            self._autosave()
            self._refresh_recovery_page()
        except ValueError as exc:
            self._recovery_result_var.set(str(exc))

    def _start_recovery_clicker(self):
        if not self._recovery_click_active:
            status = self.game.recovery_status()
            if status["locked"] or status["remaining"] <= 0:
                self._refresh_recovery_page()
                return
            self._recovery_click_active = True
            self._recovery_clicks = 0
            self._recovery_click_deadline = time.perf_counter() + 15.0
            self._clicker_action_btn.configure(text="CLICK!", background="#d1644c")
            self._update_recovery_clicker()
            return
        self._recovery_clicks += 1
        self._clicker_display_var.set(f"{self._recovery_clicks} clicks")

    def _update_recovery_clicker(self):
        if not self._recovery_click_active:
            return
        remaining = self._recovery_click_deadline - time.perf_counter()
        if remaining > 0:
            self._clicker_display_var.set(
                f"{self._recovery_clicks} clicks  ·  {remaining:0.1f}s"
            )
            self.root.after(100, self._update_recovery_clicker)
            return
        self._recovery_click_active = False
        clicks = self._recovery_clicks
        self._clicker_action_btn.configure(text="START", background="#287c68")
        self._clicker_display_var.set(f"Finished: {clicks}")
        self._pay_recovery_reward(
            "Clicker", min(12.5, clicks * 0.25), f"{clicks} clicks"
        )

    def _start_recovery_reaction(self):
        if self._reaction_ready:
            elapsed_ms = max(1, int((time.perf_counter() - self._reaction_started_at) * 1000))
            self._reaction_ready = False
            self._reaction_started_at = None
            base = 25.0 if elapsed_ms <= 250 else 18.0 if elapsed_ms <= 400 else 10.0 if elapsed_ms <= 650 else 5.0
            self._reaction_display_var.set(f"{elapsed_ms} ms")
            self._reaction_action_btn.configure(text="START", background="#36658c")
            self._pay_recovery_reward("Reaction", base, f"{elapsed_ms} ms")
            return
        if self._reaction_started_at is not None:
            self._reaction_generation += 1
            self._reaction_started_at = None
            self._reaction_display_var.set("Too early — no reward")
            self._reaction_action_btn.configure(text="START", background="#36658c")
            return
        status = self.game.recovery_status()
        if status["locked"] or status["remaining"] <= 0:
            return
        self._reaction_started_at = 0.0
        self._reaction_generation += 1
        generation = self._reaction_generation
        self._reaction_display_var.set("WAIT…")
        self._reaction_action_btn.configure(text="WAIT…", background="#8a6738")
        self.root.after(
            self.game.recovery.reaction_delay_ms(),
            lambda token=generation: self._arm_recovery_reaction(token),
        )

    def _arm_recovery_reaction(self, generation):
        if generation != self._reaction_generation or self._reaction_started_at != 0.0:
            return
        self._reaction_ready = True
        self._reaction_started_at = time.perf_counter()
        self._reaction_display_var.set("CLICK NOW!")
        self._reaction_action_btn.configure(text="CLICK!", background="#25955e")

    def _start_recovery_memory(self):
        if self._memory_answer is None:
            status = self.game.recovery_status()
            if status["locked"] or status["remaining"] <= 0:
                return
            self._memory_answer = self.game.recovery.memory_sequence()
            self._memory_display_var.set("  ".join(self._memory_answer))
            self._memory_action_btn.configure(text="MEMORIZE…", state="disabled")
            self.root.after(2500, self._hide_recovery_memory)
            return
        guess = self._memory_entry_var.get().strip().replace(" ", "")
        if len(guess) != len(self._memory_answer) or not guess.isdigit():
            self._recovery_result_var.set("Enter the four remembered figures.")
            return
        correct = sum(a == b for a, b in zip(guess, self._memory_answer))
        answer = self._memory_answer
        self._memory_answer = None
        self._memory_entry_var.set("")
        self._memory_entry.configure(state="disabled")
        self._memory_display_var.set("  ".join(answer))
        self._memory_action_btn.configure(text="SHOW SEQUENCE")
        self._pay_recovery_reward("Memory", correct * 5.0, f"{correct}/4 correct")

    def _hide_recovery_memory(self):
        if self._memory_answer is None:
            return
        self._memory_display_var.set("?  ?  ?  ?  ?  ?  ?  ?  ?")
        self._memory_entry.configure(state="normal")
        self._memory_entry.focus_set()
        self._memory_action_btn.configure(text="SUBMIT", state="normal")

    def _build_progression_page(self):
        page = ttk.Frame(self.container, padding=8)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)
        self.pages["progression"] = page

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(
            header, text="Organization progression",
            font=("Segoe UI", 15, "bold"),
        ).pack(side="left")
        ttk.Button(
            header, text="Dashboard", command=lambda: self._show("dashboard")
        ).pack(side="right")
        ttk.Button(
            header, text="Refresh", command=lambda: self._refresh_progression_page(True)
        ).pack(side="right", padx=(0, 6))

        self._progression_summary_var = tk.StringVar()
        summary = ttk.LabelFrame(page, text="Long-term strategy")
        summary.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(
            summary, textvariable=self._progression_summary_var,
            anchor="w", justify="left",
        ).pack(side="left", fill="x", expand=True, padx=10, pady=7)
        self._progression_branch_buttons = {}
        branch_box = ttk.Frame(summary)
        branch_box.pack(side="right", padx=8, pady=5)
        for branch in BRANCHES:
            button = ttk.Button(
                branch_box, text=branch,
                command=lambda selected=branch: self._choose_progression_branch(selected),
            )
            button.pack(side="left", padx=2)
            self._progression_branch_buttons[branch] = button

        self._progression_planning_frame = ttk.LabelFrame(
            page, text="Risk Office — active organization modifiers"
        )
        self._progression_planning_frame.grid(
            row=2, column=0, sticky="ew", pady=(0, 6)
        )
        self._progression_effects_var = tk.StringVar()
        ttk.Label(
            self._progression_planning_frame,
            textvariable=self._progression_effects_var,
            anchor="w",
        ).pack(fill="x", padx=10, pady=6)

        tree_frame = ttk.Frame(page)
        tree_frame.grid(row=3, column=0, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        x_scroll = ttk.Scrollbar(tree_frame, orient="horizontal")
        y_scroll = ttk.Scrollbar(tree_frame, orient="vertical")
        self._progression_canvas = tk.Canvas(
            tree_frame, background="#101a22", highlightthickness=0,
            xscrollcommand=x_scroll.set, yscrollcommand=y_scroll.set,
        )
        x_scroll.configure(command=self._progression_canvas.xview)
        y_scroll.configure(command=self._progression_canvas.yview)
        self._progression_canvas.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        self._progression_canvas.configure(scrollregion=(0, 0, 1420, 1400))
        self._progression_canvas.bind(
            "<MouseWheel>",
            lambda event: self._scroll_canvas_with_mouse(
                event, self._progression_canvas, horizontal=False
            ),
        )
        self._progression_canvas.bind(
            "<Shift-MouseWheel>",
            lambda event: self._scroll_canvas_with_mouse(
                event, self._progression_canvas, horizontal=True
            ),
        )
        self._progression_canvas.bind(
            "<Button-4>",
            lambda event: self._scroll_canvas_linux(
                event, self._progression_canvas, horizontal=False, direction=-1
            ),
        )
        self._progression_canvas.bind(
            "<Button-5>",
            lambda event: self._scroll_canvas_linux(
                event, self._progression_canvas, horizontal=False, direction=1
            ),
        )
        self._progression_selected_id = None
        self._progression_popup = None
        self._last_progression_signature = None
        self._refresh_progression_page(force=True)

    def _refresh_progression_page(self, force=False):
        if not hasattr(self, "_progression_canvas"):
            return
        manager = self.game.progression
        manager.observe(self.game)
        purchased = len(manager.purchased_days)
        branch = manager.specialization or "Not chosen"
        self._progression_summary_var.set(
            f"Day {self.game.market.day}   |   Cash ${self.game.portfolio.cash:,.2f}   |   "
            f"Upgrades {purchased}/{len(UPGRADE_BY_ID)}   |   Primary path: {branch}\n"
            "There is no final day or millionaire finish line: upgrades help you outgrow and absorb your rivals."
        )
        if manager.has_capability("unlock_planning"):
            values = manager.effect_values()
            self._progression_effects_var.set(
                f"Fees {values['fee_rate'] * 100:.4f}%   |   "
                f"Slippage {values['slippage_bps']:.3f} bps   |   "
                f"Loan limit ${values['loan_limit']:,.0f}   |   "
                f"Savings {values['savings_rate'] * 100:.2f}%/year   |   "
                f"Brain-teaser rewards ×{values['reward_multiplier']:.2f}"
            )
            self._progression_planning_frame.grid()
        else:
            self._progression_planning_frame.grid_remove()
        specialization_portal_open = "C0" in manager.purchased_days
        can_choose = specialization_portal_open and manager.specialization is None
        for branch_name, button in self._progression_branch_buttons.items():
            if not specialization_portal_open:
                button.configure(text="???", state="disabled")
            elif manager.specialization == branch_name:
                button.configure(text=f"✓ {branch_name}", state="disabled")
            else:
                button.configure(
                    text=branch_name,
                    state="normal" if can_choose else "disabled",
                )
        signature = (
            self.game.market.day, round(self.game.portfolio.cash, 2),
            tuple(sorted(manager.purchased_days.items())), manager.specialization,
            len(self.game.portfolio.trades), len(self.game.achievements.unlocked_days),
            len(self.game.brain_teasers.used_ids), manager.ever_outranked_rival,
        )
        if force or signature != self._last_progression_signature:
            self._last_progression_signature = signature
            self._draw_progression_tree()
        if self._progression_selected_id and self._progression_popup_is_open():
            self._refresh_progression_popup()

    @staticmethod
    def _scroll_canvas_with_mouse(event, canvas, horizontal=False):
        delta = int(getattr(event, "delta", 0))
        if delta == 0:
            return "break"
        units = -1 if delta > 0 else 1
        if horizontal:
            canvas.xview_scroll(units * 3, "units")
        else:
            canvas.yview_scroll(units * 3, "units")
        return "break"

    @staticmethod
    def _scroll_canvas_linux(event, canvas, horizontal=False, direction=1):
        if horizontal:
            canvas.xview_scroll(direction * 3, "units")
        else:
            canvas.yview_scroll(direction * 3, "units")
        return "break"

    def _draw_progression_tree(self):
        canvas = self._progression_canvas
        canvas.delete("all")
        manager = self.game.progression
        center_x, center_y = 710, 770
        tree_unlocked = manager.has_capability("unlock_tree")
        portal_x, portal_y = center_x, 650
        positions = {"C0": (center_x, center_y)}
        for index, node in enumerate(GENERAL):
            positions[node.id] = (center_x, 900 + index * 88)
        branch_x = dict(zip(BRANCHES, (185, 535, 885, 1235)))
        for branch in BRANCHES:
            for index, node in enumerate(BRANCH_NODES[branch]):
                positions[node.id] = (branch_x[branch], 535 - index * 76)

        if not tree_unlocked:
            visible_ids = {"C0"}
            canvas.configure(scrollregion=(0, 430, 1420, 1060))
        else:
            visible_ids = set(UPGRADE_BY_ID)
            canvas.configure(scrollregion=(0, 0, 1420, 1470))

        for node in UPGRADE_BY_ID.values():
            if (
                node.id in visible_ids
                and node.prerequisite
                and node.prerequisite in visible_ids
            ):
                if node.branch in BRANCHES and node.tier == 1:
                    x1, y1 = portal_x, portal_y
                else:
                    x1, y1 = positions[node.prerequisite]
                x2, y2 = positions[node.id]
                bought_path = (
                    node.prerequisite in manager.purchased_days
                    and node.id in manager.purchased_days
                )
                canvas.create_line(
                    x1, y1 + (28 if y2 > y1 else -28),
                    x2, y2 - (28 if y2 > y1 else -28),
                    fill="#d7ae53" if bought_path else "#42515d",
                    width=4 if bought_path else 2,
                )

        canvas.create_text(
            center_x, center_y - 58, text="START HERE", fill="#d9e2e8",
            font=("Segoe UI", 12, "bold"),
        )
        if not tree_unlocked:
            canvas.create_text(
                center_x, center_y + 100,
                text="Purchase The First Ledger to reveal the General branch and the specialization portal.",
                fill="#91a3af", font=("Segoe UI", 10), width=620,
            )
        else:
            canvas.create_line(
                center_x, center_y - 34, portal_x, portal_y + 34,
                fill="#d7ae53", width=3,
            )
            canvas.create_oval(
                portal_x - 125, portal_y - 34, portal_x + 125, portal_y + 34,
                fill="#342b46", outline="#a98bd4", width=2,
            )
            canvas.create_text(
                portal_x, portal_y - 7, text="SPECIALIZATIONS",
                fill="#ffffff", font=("Segoe UI", 10, "bold"),
            )
            canvas.create_text(
                portal_x, portal_y + 13,
                text=manager.specialization or "Choose one primary path",
                fill="#cbb9df", font=("Segoe UI", 8),
            )
            canvas.create_text(
                center_x, 855, text="GENERAL",
                fill="#d9e2e8", font=("Segoe UI", 11, "bold"),
            )
            for branch, x in branch_x.items():
                canvas.create_text(
                    x, 585, text=branch.upper(), fill="#d9e2e8",
                    font=("Segoe UI", 11, "bold"),
                )

        for node in UPGRADE_BY_ID.values():
            if node.id not in visible_ids:
                continue
            x, y = positions[node.id]
            revealed = manager.is_revealed(node.id)
            status = manager.status(self.game, node.id) if revealed else {"state": "locked"}
            if not revealed:
                fill, outline, text_color = "#171e24", "#35414b", "#65727c"
            elif status["state"] == "purchased":
                fill, outline, text_color = "#1f7753", "#7ee2ac", "#ffffff"
            elif status["state"] == "available":
                fill, outline, text_color = "#8c6420", "#ffd36b", "#ffffff"
            elif manager.specialization and node.branch not in {"Center", "General", manager.specialization}:
                fill, outline, text_color = "#222b32", "#35414b", "#65727c"
            else:
                fill, outline, text_color = "#26343e", "#526675", "#c8d2d9"
            tag = f"upgrade:{node.id}"
            canvas.create_rectangle(
                x - 145, y - 32, x + 145, y + 32,
                fill=fill, outline=outline, width=2, tags=(tag, "node"),
            )
            title = node.title if revealed else "???"
            price = ("" if not revealed else ("FREE" if node.price == 0 else f"${node.price:,.0f}"))
            canvas.create_text(
                x, y - 8, text=title, fill=text_color,
                font=("Segoe UI", 9, "bold"), width=270, tags=(tag, "node"),
            )
            canvas.create_text(
                x, y + 14, text=price, fill=text_color,
                font=("Segoe UI", 8), tags=(tag, "node"),
            )
            if revealed:
                canvas.tag_bind(tag, "<Button-1>", lambda _event, node_id=node.id: self._select_progression_node(node_id))
                canvas.tag_bind(tag, "<Enter>", lambda _event: canvas.configure(cursor="hand2"))
                canvas.tag_bind(tag, "<Leave>", lambda _event: canvas.configure(cursor=""))

    def _select_progression_node(self, node_id):
        self._progression_selected_id = node_id
        if not self._progression_popup_is_open():
            self._build_progression_popup()
        self._refresh_progression_popup()
        self._progression_popup.deiconify()
        self._progression_popup.lift()

    def _progression_popup_is_open(self):
        popup = getattr(self, "_progression_popup", None)
        try:
            return bool(popup and popup.winfo_exists())
        except Exception:
            return False

    def _build_progression_popup(self):
        popup = tk.Toplevel(self.root)
        self._progression_popup = popup
        popup.title("Upgrade details")
        popup.geometry("640x500")
        popup.minsize(560, 440)
        popup.transient(self.root)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(3, weight=1)
        popup.protocol("WM_DELETE_WINDOW", popup.withdraw)

        self._progression_popup_title_var = tk.StringVar()
        self._progression_popup_state_var = tk.StringVar()
        self._progression_popup_description_var = tk.StringVar()
        self._progression_popup_effect_var = tk.StringVar()
        self._progression_popup_comparison_var = tk.StringVar()
        self._progression_popup_requirements_var = tk.StringVar()

        heading = ttk.Frame(popup, padding=(18, 16, 18, 8))
        heading.grid(row=0, column=0, sticky="ew")
        heading.columnconfigure(0, weight=1)
        ttk.Label(
            heading, textvariable=self._progression_popup_title_var,
            font=("Segoe UI", 16, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            heading, textvariable=self._progression_popup_state_var,
            font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=1, sticky="e")

        ttk.Label(
            popup, textvariable=self._progression_popup_description_var,
            justify="left", anchor="w", wraplength=590,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))

        effect = ttk.LabelFrame(popup, text="Real effect", padding=10)
        effect.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 10))
        effect.columnconfigure(0, weight=1)
        ttk.Label(
            effect, textvariable=self._progression_popup_effect_var,
            font=("Segoe UI", 10, "bold"), wraplength=570, justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            effect, textvariable=self._progression_popup_comparison_var,
            justify="left", anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(7, 0))

        requirements = ttk.LabelFrame(popup, text="Purchase conditions", padding=10)
        requirements.grid(row=3, column=0, sticky="nsew", padx=18, pady=(0, 10))
        requirements.columnconfigure(0, weight=1)
        ttk.Label(
            requirements, textvariable=self._progression_popup_requirements_var,
            justify="left", anchor="nw", wraplength=570,
        ).grid(row=0, column=0, sticky="nsew")

        actions = ttk.Frame(popup, padding=(18, 4, 18, 16))
        actions.grid(row=5, column=0, sticky="ew")
        self._progression_popup_buy_btn = ttk.Button(
            actions, text="Purchase", command=self._purchase_progression_node
        )
        self._progression_popup_buy_btn.pack(side="right")
        ttk.Button(
            actions, text="Close", command=popup.withdraw
        ).pack(side="right", padx=(0, 8))

        popup.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - 640) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - 500) // 2)
        popup.geometry(f"+{x}+{y}")

    def _refresh_progression_popup(self):
        node_id = self._progression_selected_id
        if not node_id or not self._progression_popup_is_open():
            return
        node = UPGRADE_BY_ID[node_id]
        status = self.game.progression.status(self.game, node_id)
        state_titles = {
            "purchased": "OWNED",
            "available": "READY TO PURCHASE",
            "locked": "LOCKED",
        }
        self._progression_popup_title_var.set(
            f"{node.title}   ·   {node.branch} / tier {node.tier}"
        )
        self._progression_popup_state_var.set(state_titles[status["state"]])
        self._progression_popup_description_var.set(node.description)
        self._progression_popup_effect_var.set(node.effect)
        self._progression_popup_comparison_var.set(
            self._format_upgrade_effect_comparison(
                self.game.progression, node, status["state"] == "purchased"
            )
        )
        if status["state"] == "purchased":
            requirements = (
                f"Purchased on day {self.game.progression.purchased_days[node.id]}.\n"
                "This effect is active and included in the values shown above."
            )
        elif status["reasons"]:
            requirements = "\n".join(f"• {reason}" for reason in status["reasons"])
        else:
            requirements = "✓ Every requirement is satisfied."
        self._progression_popup_requirements_var.set(requirements)
        self._progression_popup_buy_btn.configure(
            text="Owned" if status["state"] == "purchased" else (
                "Unlock free" if node.price == 0 else f"Purchase  ${node.price:,.0f}"
            ),
            state="normal" if status["state"] == "available" else "disabled",
        )

    @staticmethod
    def _format_upgrade_effect_comparison(manager, node, purchased=False):
        before = manager.effect_values(
            excluded_node_id=node.id if purchased else None
        )
        after = manager.effect_values(
            additional_node_id=None if purchased else node.id
        )
        lines = []
        labels = {
            "fee_multiplier": (
                "Trading fees", "fee_rate",
                lambda value: f"{value * 100:.4f}%",
            ),
            "slippage_multiplier": (
                "Base slippage", "slippage_bps",
                lambda value: f"{value:.3f} bps",
            ),
            "loan_bonus": (
                "Loan limit", "loan_limit",
                lambda value: f"${value:,.0f}",
            ),
            "savings_rate_bonus": (
                "Savings yield", "savings_rate",
                lambda value: f"{value * 100:.2f}%/year",
            ),
            "reward_bonus": (
                "Brain-teaser rewards", "reward_multiplier",
                lambda value: f"×{value:.2f}",
            ),
        }
        capabilities = {
            "unlock_tree": "Progression tree: hidden  →  revealed",
            "unlock_planning": "Organization modifier panel: locked  →  active",
            "technical_analysis": "Trader Desk: locked  →  full technical-analysis station",
            "protective_orders": "Stop-loss, take-profit and OCO protection: locked  →  available",
            "short_selling": "Short selling and covering: locked  →  available",
            "margin_account": "Margin account: locked  →  up to 1.5x gross exposure",
            "advanced_orders": "Conditional and trailing orders: locked  →  available",
            "algorithm_lab": "Sandboxed algorithm laboratory: locked  →  one strategy",
            "quant_infrastructure": "Backtests, paper trading and three strategies: locked  →  available",
            "news_analysis": "Exact public-news analysis: locked  →  available",
            "source_network": "One-day-ahead source leads: locked  →  available",
            "verification_cell": "Five-day source verification: locked  →  available",
            "investigation_unit": "$3,000 targeted seven-day investigations: locked  →  available",
            "editorial_desk": "Publishing, commissions and reputation: locked  →  available",
            "sector_intelligence": "Secondary event spillovers: hidden  →  mapped",
            "global_news_agency": "Keep, sell or release intelligence: locked  →  available",
        }
        seen = set()
        for modifier, _amount in node.modifiers:
            if modifier in seen:
                continue
            seen.add(modifier)
            if modifier in capabilities:
                lines.append(capabilities[modifier])
                continue
            if modifier not in labels:
                continue
            label, value_key, formatter = labels[modifier]
            lines.append(
                f"{label}: {formatter(before[value_key])}  →  "
                f"{formatter(after[value_key])}"
            )
        return "\n".join(lines) or "No numerical modifier."

    def _choose_progression_branch(self, branch):
        if not messagebox.askyesno(
            "Choose specialization",
            f"Make {branch} your permanent primary specialization?\n\n"
            "The other branches will remain unavailable in this first version.",
            parent=self.root,
        ):
            return
        try:
            self.game.progression.choose_specialization(self.game, branch)
            self._autosave()
            self._refresh_progression_page(force=True)
        except Exception as exc:
            messagebox.showerror("Specialization", str(exc), parent=self.root)

    def _purchase_progression_node(self):
        node_id = self._progression_selected_id
        if not node_id:
            return
        node = UPGRADE_BY_ID[node_id]
        if not messagebox.askyesno(
            "Confirm upgrade",
            f"Purchase {node.title} for ${node.price:,.0f}?\n\n"
            f"{node.effect}\nThe cost is deducted from available cash.",
            parent=self._progression_popup if self._progression_popup_is_open() else self.root,
        ):
            return
        try:
            bought = self.game.progression.purchase(self.game, node_id)
            self.game.achievements.evaluate(self.game)
            self._autosave()
            self._refresh_all_financial_views()
            self._refresh_progression_page(force=True)
            self._refresh_progression_popup()
            messagebox.showinfo(
                "Upgrade acquired",
                f"{bought.title} is now active.\n\n{bought.effect}",
                parent=self._progression_popup if self._progression_popup_is_open() else self.root,
            )
        except Exception as exc:
            messagebox.showerror(
                "Upgrade unavailable", str(exc),
                parent=self._progression_popup if self._progression_popup_is_open() else self.root,
            )

    def _show_progression_discovery(self):
        self._auto_running = False
        self._update_auto_widgets()
        open_tree = messagebox.askyesno(
            "A new path opens",
            "Day 55 — You now understand the market well enough to build an organization.\n\n"
            "The PROGRESSION tab is available. Begin at its center by purchasing "
            "The First Ledger for $2,000. This reveals an independent General branch "
            "and the specialization portal.\n\nOpen it now?",
            parent=self.root,
        )
        if open_tree:
            self._show("progression")
            self._refresh_progression_page(force=True)

    def _build_trader_page(self):
        page = ttk.Frame(self.container, padding=8)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)
        self.pages["trader"] = page

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        header.columnconfigure(1, weight=1)
        ttk.Label(
            header, text="Trader Pro — Technical Analysis Station",
            font=("Segoe UI", 15, "bold"),
        ).grid(row=0, column=0, sticky="w")
        self._trader_admin_var = tk.StringVar()
        ttk.Label(
            header, textvariable=self._trader_admin_var,
            foreground="#8a5a00", font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=1, sticky="w", padx=12)
        ttk.Button(
            header, text="Dashboard", command=lambda: self._show("dashboard")
        ).grid(row=0, column=3, padx=(6, 0))

        controls = ttk.LabelFrame(page, text="Asset and reading depth", padding=7)
        controls.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        controls.columnconfigure(8, weight=1)
        self._trader_type_var = tk.StringVar()
        self._trader_ticker_var = tk.StringVar()
        ttk.Label(controls, text="Type").grid(row=0, column=0, padx=(0, 4))
        self._trader_type_cb = ttk.Combobox(
            controls, textvariable=self._trader_type_var, state="readonly", width=16,
            values=tuple(self.game.market.assets),
        )
        self._trader_type_cb.grid(row=0, column=1, padx=(0, 10))
        self._trader_type_cb.bind("<<ComboboxSelected>>", self._refresh_trader_tickers)
        ttk.Label(controls, text="Asset").grid(row=0, column=2, padx=(0, 4))
        self._trader_ticker_cb = ttk.Combobox(
            controls, textvariable=self._trader_ticker_var, state="readonly", width=12,
        )
        self._trader_ticker_cb.grid(row=0, column=3, padx=(0, 10))
        ttk.Button(
            controls, text="ANALYZE", command=self._run_technical_analysis
        ).grid(row=0, column=4, padx=3)
        ttk.Button(
            controls, text="SCAN MARKET", command=self._scan_technical_market
        ).grid(row=0, column=5, padx=3)
        ttk.Button(
            controls, text="SELECT ON DASHBOARD", command=self._use_trader_asset
        ).grid(row=0, column=6, padx=3)
        ttk.Button(
            controls, text="TRADING TOOLS", command=self._open_trader_tools
        ).grid(row=0, column=7, padx=3)
        ttk.Label(
            controls,
            text="Uses past and current public prices only — no future information.",
            foreground="#66727e",
        ).grid(row=0, column=8, sticky="e")

        capability_frame = ttk.Frame(page)
        capability_frame.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self._trader_capability_labels = {}
        capability_names = (
            ("technical_analysis", "Analysis"),
            ("protective_orders", "Protection"),
            ("short_selling", "Short"),
            ("margin_account", "Margin"),
            ("advanced_orders", "Advanced orders"),
            ("algorithm_lab", "Algorithms"),
            ("quant_infrastructure", "Quant infrastructure"),
        )
        for column, (capability, label) in enumerate(capability_names):
            widget = tk.Label(
                capability_frame, text=label, padx=10, pady=4,
                font=("Segoe UI", 8, "bold"), relief="solid", borderwidth=1,
            )
            widget.grid(row=0, column=column, padx=(0, 4), sticky="ew")
            capability_frame.columnconfigure(column, weight=1)
            self._trader_capability_labels[capability] = widget

        body = ttk.Panedwindow(page, orient="horizontal")
        body.grid(row=3, column=0, sticky="nsew")
        left = ttk.Frame(body, padding=(0, 0, 5, 0))
        right = ttk.Frame(body, padding=(5, 0, 0, 0))
        body.add(left, weight=2)
        body.add(right, weight=3)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)

        self._trader_summary_var = tk.StringVar(value="Select an asset, then press ANALYZE.")
        summary = ttk.LabelFrame(left, text="Fast reading", padding=10)
        summary.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(
            summary, textvariable=self._trader_summary_var,
            justify="left", wraplength=410, font=("Segoe UI", 10, "bold"),
        ).pack(fill="x")
        self._trader_guidance_var = tk.StringVar()
        ttk.Label(
            summary, textvariable=self._trader_guidance_var,
            justify="left", wraplength=410, foreground="#475768",
        ).pack(fill="x", pady=(7, 0))

        signals = ttk.LabelFrame(left, text="Signals and contradictions", padding=8)
        signals.grid(row=1, column=0, sticky="nsew")
        signals.columnconfigure(0, weight=1)
        signals.rowconfigure(0, weight=1)
        self._trader_signal_text = tk.Text(
            signals, wrap="word", height=18, state="disabled",
            font=("Segoe UI", 9), background="#ffffff", relief="flat",
        )
        signal_scroll = ttk.Scrollbar(signals, command=self._trader_signal_text.yview)
        self._trader_signal_text.configure(yscrollcommand=signal_scroll.set)
        self._trader_signal_text.grid(row=0, column=0, sticky="nsew")
        signal_scroll.grid(row=0, column=1, sticky="ns")

        scanner = ttk.LabelFrame(right, text="Market opportunities — strongest readable setups")
        scanner.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        columns = ("asset", "regime", "score", "confidence", "risk")
        self._trader_scan_tv = ttk.Treeview(
            scanner, columns=columns, show="headings", height=5, selectmode="browse"
        )
        for column, title, width in (
            ("asset", "Asset", 130), ("regime", "Reading", 130),
            ("score", "Score", 65), ("confidence", "Quality", 75),
            ("risk", "Risk", 80),
        ):
            self._trader_scan_tv.heading(column, text=title)
            self._trader_scan_tv.column(column, width=width, anchor="center")
        self._trader_scan_tv.pack(fill="x", padx=5, pady=5)
        self._trader_scan_tv.bind("<Double-1>", self._open_scanned_asset)

        indicator_frame = ttk.LabelFrame(right, text="Indicator detail")
        indicator_frame.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self._trader_indicator_tv = ttk.Treeview(
            indicator_frame, columns=("indicator", "value", "reading"),
            show="headings", height=6, selectmode="none",
        )
        for column, title, width, anchor in (
            ("indicator", "Indicator", 180, "w"),
            ("value", "Current value", 115, "center"),
            ("reading", "How to read it", 330, "w"),
        ):
            self._trader_indicator_tv.heading(column, text=title)
            self._trader_indicator_tv.column(column, width=width, anchor=anchor)
        self._trader_indicator_tv.pack(fill="x", padx=5, pady=5)

        chart_frame = ttk.LabelFrame(right, text="Price, moving averages and Bollinger envelope")
        chart_frame.grid(row=2, column=0, sticky="nsew")
        chart_frame.columnconfigure(0, weight=1)
        chart_frame.rowconfigure(0, weight=1)
        self._trader_chart = tk.Canvas(
            chart_frame, background="#ffffff", highlightthickness=0, height=260,
        )
        self._trader_chart.grid(row=0, column=0, sticky="nsew", padx=5, pady=5)
        self._trader_chart.bind("<Configure>", lambda _event: self._draw_trader_chart())
        self._trader_current_report = None
        self._trader_scan_reports = {}
        self._refresh_trader_page()

    def _refresh_trader_tickers(self, _event=None):
        asset_type = self._trader_type_var.get()
        tickers = tuple(sorted(self.game.market.assets.get(asset_type, {})))
        self._trader_ticker_cb.configure(values=tickers)
        if self._trader_ticker_var.get() not in tickers:
            self._trader_ticker_var.set(tickers[0] if tickers else "")

    def _refresh_trader_page(self):
        if not hasattr(self, "_trader_type_cb"):
            return
        types = tuple(self.game.market.assets)
        self._trader_type_cb.configure(values=types)
        selected_symbol = self.asset_var.get()
        if ":" in selected_symbol:
            asset_type, ticker = selected_symbol.split(":", 1)
        else:
            asset_type = self._trader_type_var.get() or (types[0] if types else "")
            ticker = self._trader_ticker_var.get()
        self._trader_type_var.set(asset_type)
        self._refresh_trader_tickers()
        if ticker in self.game.market.assets.get(asset_type, {}):
            self._trader_ticker_var.set(ticker)
        self._trader_admin_var.set(
            f"ADMIN TEST MODE — {self.game.player_name}" if self.game.admin_mode else ""
        )
        for capability, widget in self._trader_capability_labels.items():
            active = self.game.progression.has_capability(capability)
            widget.configure(
                text=("✓ " if active else "🔒 ") + widget.cget("text").lstrip("✓🔒 "),
                background="#dff3e6" if active else "#e9edf1",
                foreground="#236b3b" if active else "#76818b",
            )
        if self.game.progression.has_capability("technical_analysis"):
            self._scan_technical_market(silent=True)

    def _run_technical_analysis(self):
        try:
            report = self.game.technical_report(
                self._trader_type_var.get(), self._trader_ticker_var.get()
            )
        except Exception as exc:
            messagebox.showerror("Technical analysis", str(exc), parent=self.root)
            return
        self._display_technical_report(report)

    def _scan_technical_market(self, silent=False):
        try:
            reports = self.game.technical_scan(5)
        except Exception as exc:
            if not silent:
                messagebox.showerror("Market scan", str(exc), parent=self.root)
            return
        self._trader_scan_reports = {report["symbol"]: report for report in reports}
        tree = self._trader_scan_tv
        tree.delete(*tree.get_children())
        for report in reports:
            tree.insert(
                "", "end", iid=report["symbol"],
                values=(report["symbol"], report["regime"], f"{report['score']:+d}",
                        f"{report['confidence']}%", report["risk"]),
            )

    def _open_scanned_asset(self, _event=None):
        selected = self._trader_scan_tv.selection()
        if not selected:
            return
        symbol = selected[0]
        asset_type, ticker = symbol.split(":", 1)
        self._trader_type_var.set(asset_type)
        self._refresh_trader_tickers()
        self._trader_ticker_var.set(ticker)
        self._display_technical_report(self._trader_scan_reports[symbol])

    def _display_technical_report(self, report):
        self._trader_current_report = report
        self._trader_summary_var.set(
            f"{report['symbol']}  ·  {report['regime']}  ·  risk {report['risk'].lower()}\n"
            f"Reading quality {report['confidence']}% from {report['history_points']} price points.\n\n"
            f"{report['summary']}"
        )
        low, high = report["entry_zone"]
        self._trader_guidance_var.set(
            f"Indicative observation zone: ${low:,.2f}–${high:,.2f}   |   "
            f"Invalidation reference: ${report['invalidation']:,.2f}\n"
            f"Risk-sized ceiling: {report['suggested_capital_pct']:.1f}% of capital   |   "
            f"Working horizon: {report['horizon']}"
        )
        lines = []
        lines.append("BULLISH SIGNALS\n" + (
            "\n".join(f"  + {item}" for item in report["bullish_signals"]) or "  None confirmed yet."
        ))
        lines.append("BEARISH SIGNALS\n" + (
            "\n".join(f"  − {item}" for item in report["bearish_signals"]) or "  None confirmed yet."
        ))
        lines.append("CONTRADICTIONS\n" + (
            "\n".join(f"  ! {item}" for item in report["contradictions"]) or "  No major contradiction detected."
        ))
        self._trader_signal_text.configure(state="normal")
        self._trader_signal_text.delete("1.0", "end")
        self._trader_signal_text.insert("1.0", "\n\n".join(lines))
        self._trader_signal_text.configure(state="disabled")
        tree = self._trader_indicator_tv
        tree.delete(*tree.get_children())
        readings = {
            "MA 5": "Very short trend", "MA 10": "Short trend",
            "MA 20": "Intermediate reference", "MA 30": "Slower trend",
            "RSI 14": "Below 30 depressed; above 70 stretched",
            "Momentum 5d (%)": "Recent directional force",
            "Momentum 20d (%)": "Broader directional force",
            "Annualized volatility (%)": "Dispersion, not direction",
            "Bollinger lower": "Lower statistical envelope",
            "Bollinger middle": "20-day average",
            "Bollinger upper": "Upper statistical envelope",
            "Support 20d": "Recent observed floor",
            "Resistance 20d": "Recent observed ceiling",
        }
        for name, value in report["indicators"].items():
            tree.insert("", "end", values=(name, format_indicator(name, value), readings[name]))
        self._draw_trader_chart()

    def _draw_trader_chart(self):
        canvas = getattr(self, "_trader_chart", None)
        report = getattr(self, "_trader_current_report", None)
        if canvas is None:
            return
        canvas.delete("all")
        width, height = max(300, canvas.winfo_width()), max(180, canvas.winfo_height())
        if not report:
            canvas.create_text(
                width / 2, height / 2, text="Run an analysis to display the chart.",
                fill="#788590", font=("Segoe UI", 10),
            )
            return
        history = self.game.market.price_history.get(report["symbol"], [])[-80:]
        prices = [float(price) for _day, price in history]
        if not prices:
            return
        series = {"Price": prices}
        for window in (10, 20, 30):
            values = [None] * len(prices)
            for index in range(window - 1, len(prices)):
                values[index] = sum(prices[index - window + 1 : index + 1]) / window
            series[f"MA{window}"] = values
        lower, upper = [None] * len(prices), [None] * len(prices)
        for index in range(19, len(prices)):
            sample = prices[index - 19 : index + 1]
            middle = sum(sample) / 20
            std = math.sqrt(sum((value - middle) ** 2 for value in sample) / 20)
            lower[index], upper[index] = middle - 2 * std, middle + 2 * std
        series["Band"] = lower
        series["Band upper"] = upper
        finite = [value for values in series.values() for value in values if value is not None]
        lo, hi = min(finite), max(finite)
        if hi <= lo:
            hi = lo + 1
        pad_x, pad_y = 48, 24
        x = lambda index: pad_x + index * (width - 2 * pad_x) / max(1, len(prices) - 1)
        y = lambda value: height - pad_y - (value - lo) * (height - 2 * pad_y) / (hi - lo)
        for grid in range(5):
            yy = pad_y + grid * (height - 2 * pad_y) / 4
            canvas.create_line(pad_x, yy, width - pad_x, yy, fill="#e2e7eb")
        colors = {
            "Price": "#172f45", "MA10": "#2f80c0", "MA20": "#e28a24",
            "MA30": "#7b4da1", "Band": "#9aa8b4", "Band upper": "#9aa8b4",
        }
        for name, values in series.items():
            points = [(x(index), y(value)) for index, value in enumerate(values) if value is not None]
            if len(points) >= 2:
                canvas.create_line(
                    *[coordinate for point in points for coordinate in point],
                    fill=colors[name], width=2 if name != "Band" and name != "Band upper" else 1,
                    dash=(4, 3) if "Band" in name else (), smooth=False,
                )
        canvas.create_text(6, 8, anchor="nw", text=f"${hi:,.2f}", fill="#66727e")
        canvas.create_text(6, height - 8, anchor="sw", text=f"${lo:,.2f}", fill="#66727e")
        canvas.create_text(
            width - 8, 8, anchor="ne",
            text="Price   MA10   MA20   MA30   ··· Bollinger",
            fill="#42515d", font=("Segoe UI", 8),
        )

    def _use_trader_asset(self):
        asset_type, ticker = self._trader_type_var.get(), self._trader_ticker_var.get()
        if not asset_type or not ticker:
            return
        self.asset_type_var.set(asset_type)
        self.asset_ticker_var.set(ticker)
        self.asset_var.set(f"{asset_type}:{ticker}")
        self._show("dashboard")
        self._refresh_order_limits()

    def _open_trader_tools(self):
        popup = getattr(self, "_trader_tools_popup", None)
        if popup is not None:
            try:
                if popup.winfo_exists():
                    popup.deiconify()
                    popup.lift()
                    self._refresh_trader_tools()
                    return
            except Exception:
                pass
        popup = tk.Toplevel(self.root)
        self._trader_tools_popup = popup
        popup.title("Trader Pro — Execution, risk and algorithms")
        popup.geometry("980x720")
        popup.minsize(840, 620)
        popup.transient(self.root)
        popup.protocol("WM_DELETE_WINDOW", popup.withdraw)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(1, weight=1)
        self._trader_tools_status_var = tk.StringVar()
        ttk.Label(
            popup, textvariable=self._trader_tools_status_var,
            padding=(10, 8), font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=0, sticky="ew")
        notebook = ttk.Notebook(popup)
        notebook.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        execution = ttk.Frame(notebook, padding=10)
        financing = ttk.Frame(notebook, padding=10)
        algorithms = ttk.Frame(notebook, padding=10)
        notebook.add(execution, text="ORDERS & PROTECTION")
        notebook.add(financing, text="SHORT & MARGIN")
        notebook.add(algorithms, text="ALGORITHM LAB")
        self._build_trader_order_tools(execution)
        self._build_trader_financing_tools(financing)
        self._build_trader_algorithm_tools(algorithms)
        self._algo_global_loss_var.set(f"{self.game.trader.max_daily_loss_pct:g}")
        self._algo_global_exposure_var.set(f"{self.game.trader.max_gross_exposure_pct:g}")
        self._refresh_trader_tools()

    def _build_trader_order_tools(self, page):
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        protection = ttk.LabelFrame(page, text="Stop-loss / take-profit / OCO", padding=8)
        protection.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self._tool_qty_var = tk.StringVar(value="1")
        self._tool_position_side_var = tk.StringVar(value="LONG POSITION")
        self._tool_stop_var = tk.StringVar()
        self._tool_take_var = tk.StringVar()
        ttk.Label(protection, text="Position").grid(row=0, column=0, padx=(0, 4))
        ttk.Combobox(
            protection, textvariable=self._tool_position_side_var,
            values=("LONG POSITION", "SHORT POSITION"), state="readonly", width=15,
        ).grid(row=0, column=1, padx=(0, 12))
        for column, (label, variable, width) in enumerate((
            ("Quantity", self._tool_qty_var, 10),
            ("Stop price", self._tool_stop_var, 12),
            ("Take-profit price", self._tool_take_var, 12),
        ), start=1):
            ttk.Label(protection, text=label).grid(row=0, column=column * 2, padx=(0, 4))
            ttk.Entry(protection, textvariable=variable, width=width).grid(
                row=0, column=column * 2 + 1, padx=(0, 12)
            )
        self._create_protection_btn = ttk.Button(
            protection, text="CREATE PROTECTION", command=self._create_trader_protection
        )
        self._create_protection_btn.grid(row=0, column=8)
        ttk.Label(
            protection,
            text=("Long: the stop sells below the market. Short: the stop buys back above "
                  "the market; the target buys back below it."),
            foreground="#66727e",
        ).grid(row=1, column=0, columnspan=9, sticky="w", pady=(6, 0))

        advanced = ttk.LabelFrame(page, text="Conditional / trailing order", padding=8)
        advanced.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self._advanced_kind_var = tk.StringVar(value="LIMIT_BUY")
        self._advanced_trigger_var = tk.StringVar()
        self._advanced_trailing_var = tk.StringVar(value="5")
        self._advanced_expiry_var = tk.StringVar(value="30")
        self._advanced_split_var = tk.StringVar(value="1")
        ttk.Label(advanced, text="Type").grid(row=0, column=0, padx=(0, 4))
        ttk.Combobox(
            advanced, textvariable=self._advanced_kind_var, state="readonly", width=15,
            values=("LIMIT_BUY", "LIMIT_SELL", "TRAILING_STOP"),
        ).grid(row=0, column=1, padx=(0, 10))
        ttk.Label(advanced, text="Trigger").grid(row=0, column=2, padx=(0, 4))
        ttk.Entry(advanced, textvariable=self._advanced_trigger_var, width=11).grid(row=0, column=3, padx=(0, 10))
        ttk.Label(advanced, text="Trail %").grid(row=0, column=4, padx=(0, 4))
        ttk.Entry(advanced, textvariable=self._advanced_trailing_var, width=7).grid(row=0, column=5, padx=(0, 10))
        ttk.Label(advanced, text="Duration (days)").grid(row=0, column=6, padx=(0, 4))
        ttk.Entry(advanced, textvariable=self._advanced_expiry_var, width=7).grid(row=0, column=7, padx=(0, 10))
        ttk.Label(advanced, text="Slices").grid(row=0, column=8, padx=(0, 4))
        ttk.Entry(advanced, textvariable=self._advanced_split_var, width=5).grid(row=0, column=9, padx=(0, 10))
        self._create_advanced_btn = ttk.Button(
            advanced, text="PLACE ORDER", command=self._create_advanced_order
        )
        self._create_advanced_btn.grid(row=0, column=10)

        orders_frame = ttk.LabelFrame(page, text="Open and recent managed orders", padding=6)
        orders_frame.grid(row=2, column=0, sticky="nsew")
        orders_frame.columnconfigure(0, weight=1)
        orders_frame.rowconfigure(0, weight=1)
        columns = ("id", "status", "kind", "asset", "qty", "trigger", "expiry", "message")
        self._trader_orders_tv = ttk.Treeview(
            orders_frame, columns=columns, show="headings", selectmode="browse"
        )
        for column, title, width in (
            ("id", "#", 40), ("status", "Status", 80), ("kind", "Order", 110),
            ("asset", "Asset", 110), ("qty", "Qty", 70), ("trigger", "Trigger", 90),
            ("expiry", "Expires", 70), ("message", "Execution note", 230),
        ):
            self._trader_orders_tv.heading(column, text=title)
            self._trader_orders_tv.column(column, width=width, anchor="center")
        self._trader_orders_tv.grid(row=0, column=0, sticky="nsew")
        ttk.Button(
            orders_frame, text="CANCEL SELECTED", command=self._cancel_trader_order
        ).grid(row=1, column=0, sticky="e", pady=(6, 0))

    def _build_trader_financing_tools(self, page):
        page.columnconfigure(0, weight=1)
        self._trader_finance_var = tk.StringVar()
        ttk.Label(
            page, textvariable=self._trader_finance_var, justify="left",
            font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=0, sticky="ew", pady=(0, 10))
        actions = ttk.LabelFrame(page, text="Selected asset actions", padding=10)
        actions.grid(row=1, column=0, sticky="ew")
        self._finance_qty_var = tk.StringVar(value="1")
        self._margin_repay_var = tk.StringVar(value="1000")
        ttk.Label(actions, text="Quantity").grid(row=0, column=0, padx=(0, 4))
        ttk.Entry(actions, textvariable=self._finance_qty_var, width=12).grid(row=0, column=1, padx=(0, 12))
        self._short_btn = ttk.Button(actions, text="SELL SHORT", command=lambda: self._execute_financing_action("SHORT"))
        self._short_btn.grid(row=0, column=2, padx=3)
        self._cover_btn = ttk.Button(actions, text="BUY BACK / CLOSE", command=lambda: self._execute_financing_action("COVER"))
        self._cover_btn.grid(row=0, column=3, padx=3)
        self._margin_buy_btn = ttk.Button(actions, text="MARGIN BUY", command=lambda: self._execute_financing_action("MARGIN"))
        self._margin_buy_btn.grid(row=0, column=4, padx=3)
        ttk.Separator(actions, orient="vertical").grid(row=0, column=5, sticky="ns", padx=12)
        ttk.Label(actions, text="Repay margin").grid(row=0, column=6, padx=(0, 4))
        ttk.Entry(actions, textvariable=self._margin_repay_var, width=12).grid(row=0, column=7, padx=(0, 6))
        self._margin_repay_btn = ttk.Button(actions, text="REPAY", command=self._repay_trader_margin)
        self._margin_repay_btn.grid(row=0, column=8)
        self._short_positions_tv = ttk.Treeview(
            page, columns=("asset", "qty", "average", "price", "pnl", "collateral"),
            show="headings", height=10, selectmode="none",
        )
        for column, title, width in (
            ("asset", "Short asset", 140), ("qty", "Borrowed qty", 100),
            ("average", "Short average", 110), ("price", "Current price", 110),
            ("pnl", "Unrealized P&L", 130), ("collateral", "Global collateral", 130),
        ):
            self._short_positions_tv.heading(column, text=title)
            self._short_positions_tv.column(column, width=width, anchor="center")
        self._short_positions_tv.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        page.rowconfigure(2, weight=1)

    def _build_trader_algorithm_tools(self, page):
        page.columnconfigure(0, weight=1)
        page.rowconfigure(0, weight=3)
        page.rowconfigure(1, weight=1)
        lab = ttk.Notebook(page)
        self._algorithm_lab_notebook = lab
        lab.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        builder = ttk.Frame(lab, padding=8)
        editor = ttk.Frame(lab, padding=8)
        backtest = ttk.Frame(lab, padding=8)
        lab.add(builder, text="VISUAL BUILDER")
        lab.add(editor, text="CODE EDITOR")
        lab.add(backtest, text="BACKTEST")
        self._algorithm_editor_tab = editor

        self._algo_name_var = tk.StringVar(value="MA crossover")
        self._algo_budget_var = tk.StringVar(value="3")
        self._algo_orders_var = tk.StringVar(value="1")
        self._algo_loss_var = tk.StringVar(value="3")
        self._algo_paper_var = tk.BooleanVar(value=True)

        # Visual builder: players assemble readable conditions instead of writing syntax.
        builder.columnconfigure(0, weight=1)
        builder.columnconfigure(1, weight=1)
        self._algo_builder_rows = {}
        self._algo_builder_enabled = {}
        labels = (
            ("entry_long", "ENTER LONG when", 0, 0, ("MA5", ">", "MA20")),
            ("exit_long", "EXIT LONG when", 0, 1, ("MA5", "<", "MA20")),
            ("entry_short", "ENTER SHORT when", 1, 0, ("MA5", "<", "MA20")),
            ("exit_short", "EXIT SHORT when", 1, 1, ("MA5", ">", "MA20")),
        )
        for key, title, row, column, defaults in labels:
            frame = ttk.LabelFrame(builder, text=title, padding=6)
            frame.grid(row=row, column=column, sticky="nsew", padx=4, pady=4)
            frame.columnconfigure(0, weight=1)
            rows = ttk.Frame(frame)
            rows.grid(row=0, column=0, sticky="ew")
            self._algo_builder_rows[key] = []
            self._algo_builder_enabled[key] = tk.BooleanVar(
                value=key in {"entry_long", "exit_long"}
            )
            self._add_algo_condition(key, rows, defaults)
            footer = ttk.Frame(frame)
            footer.grid(row=1, column=0, sticky="ew", pady=(5, 0))
            ttk.Checkbutton(
                footer, text="Use this section",
                variable=self._algo_builder_enabled[key],
            ).pack(side="left")
            ttk.Button(
                footer, text="+ CONDITION",
                command=lambda section=key, parent=rows: self._add_algo_condition(section, parent),
            ).pack(side="right")

        settings = ttk.LabelFrame(builder, text="Position and protection", padding=7)
        settings.grid(row=2, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        self._algo_stop_var = tk.StringVar(value="5")
        self._algo_take_var = tk.StringVar(value="10")
        self._algo_trailing_var = tk.StringVar(value="4")
        self._algo_holding_var = tk.StringVar(value="30")
        for column, (label, variable) in enumerate((
            ("Capital %", self._algo_budget_var), ("Stop %", self._algo_stop_var),
            ("Target %", self._algo_take_var), ("Trailing %", self._algo_trailing_var),
            ("Max days", self._algo_holding_var),
        )):
            ttk.Label(settings, text=label).grid(row=0, column=column * 2, padx=(0, 3))
            ttk.Entry(settings, textvariable=variable, width=7).grid(row=0, column=column * 2 + 1, padx=(0, 10))
        ttk.Button(settings, text="GENERATE READABLE CODE", command=self._generate_algorithm_code).grid(row=0, column=10, padx=(8, 0))

        # Multiline editor with validation and light syntax colouring.
        editor.columnconfigure(0, weight=1)
        editor.rowconfigure(1, weight=1)
        editor_head = ttk.Frame(editor)
        editor_head.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        ttk.Label(editor_head, text="Strategy name").pack(side="left")
        ttk.Entry(editor_head, textvariable=self._algo_name_var, width=25).pack(side="left", padx=6)
        ttk.Button(editor_head, text="MOMENTUM TEMPLATE", command=self._load_algorithm_template).pack(side="left", padx=3)
        ttk.Button(editor_head, text="VALIDATE", command=self._validate_algorithm_code).pack(side="left", padx=3)
        self._algo_validation_var = tk.StringVar(value="Safe language only — no Python code is executed.")
        ttk.Label(editor_head, textvariable=self._algo_validation_var).pack(side="left", padx=8)
        code_frame = ttk.Frame(editor)
        code_frame.grid(row=1, column=0, sticky="nsew")
        code_frame.columnconfigure(1, weight=1)
        code_frame.rowconfigure(0, weight=1)
        self._algo_line_numbers = tk.Text(code_frame, width=4, padx=4, takefocus=0, state="disabled", background="#edf1f4", foreground="#6a737d", font=("Consolas", 10), wrap="none")
        self._algo_line_numbers.grid(row=0, column=0, sticky="ns")
        self._algo_code_text = tk.Text(code_frame, wrap="none", undo=True, font=("Consolas", 10), background="#101820", foreground="#e7edf2", insertbackground="white")
        self._algo_code_text.grid(row=0, column=1, sticky="nsew")
        code_scroll_y = ttk.Scrollbar(code_frame, orient="vertical")
        code_scroll_y.grid(row=0, column=2, sticky="ns")
        code_scroll_x = ttk.Scrollbar(code_frame, orient="horizontal", command=self._algo_code_text.xview)
        code_scroll_x.grid(row=1, column=1, sticky="ew")
        def scroll_code(first, last):
            code_scroll_y.set(first, last)
            self._algo_line_numbers.yview_moveto(first)
        def move_code(*args):
            self._algo_code_text.yview(*args)
            self._algo_line_numbers.yview(*args)
        code_scroll_y.configure(command=move_code)
        self._algo_code_text.configure(yscrollcommand=scroll_code, xscrollcommand=code_scroll_x.set)
        self._algo_code_text.tag_configure("keyword", foreground="#67d8ef")
        self._algo_code_text.tag_configure("section", foreground="#ffd166")
        self._algo_code_text.tag_configure("number", foreground="#a7e36b")
        self._algo_code_text.tag_configure("comment", foreground="#7f8c8d")
        self._algo_code_text.bind("<KeyRelease>", self._highlight_algorithm_code)
        self._load_algorithm_template()
        launch = ttk.Frame(editor)
        launch.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        for label, variable in (("Budget cap %", self._algo_budget_var), ("Orders/day", self._algo_orders_var), ("Max loss %", self._algo_loss_var)):
            ttk.Label(launch, text=label).pack(side="left", padx=(0, 3))
            ttk.Entry(launch, textvariable=variable, width=6).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(launch, text="Paper trading", variable=self._algo_paper_var).pack(side="left")
        self._algo_start_btn = ttk.Button(launch, text="START STRATEGY", command=self._start_trader_algorithm)
        self._algo_start_btn.pack(side="right")
        self._algo_cancel_edit_btn = ttk.Button(
            launch, text="CANCEL EDIT", command=self._cancel_algorithm_edit,
            state="disabled",
        )
        self._algo_cancel_edit_btn.pack(side="right", padx=5)

        # Backtest controls, chart, metrics and the actual trade list.
        backtest.columnconfigure(0, weight=1)
        backtest.rowconfigure(3, weight=1)
        controls = ttk.Frame(backtest)
        controls.grid(row=0, column=0, sticky="ew")
        self._backtest_start_var = tk.StringVar()
        self._backtest_end_var = tk.StringVar()
        self._backtest_capital_var = tk.StringVar(value="100000")
        self._backtest_costs_var = tk.BooleanVar(value=True)
        self._backtest_selected_var = tk.StringVar(
            value="Select a saved strategy in the table below."
        )
        ttk.Label(
            controls, textvariable=self._backtest_selected_var,
            font=("Segoe UI", 9, "bold"), foreground="#1261a0",
        ).pack(side="left", padx=(0, 14))
        for label, variable in (("Start day", self._backtest_start_var), ("End day", self._backtest_end_var), ("Initial capital", self._backtest_capital_var)):
            ttk.Label(controls, text=label).pack(side="left", padx=(0, 3))
            ttk.Entry(controls, textvariable=variable, width=10).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(controls, text="Fees + slippage", variable=self._backtest_costs_var).pack(side="left")
        self._algo_backtest_btn = ttk.Button(
            controls, text="BACKTEST SELECTED", command=self._backtest_trader_algorithm
        )
        self._algo_backtest_btn.pack(side="left", padx=7)
        self._algo_result_var = tk.StringVar(value="Run a test on market history already seen.")
        ttk.Label(backtest, textvariable=self._algo_result_var, font=("Segoe UI", 9, "bold")).grid(row=1, column=0, sticky="w", pady=5)
        comparison_frame = ttk.LabelFrame(
            backtest,
            text="Latest results by strategy · Score = alpha − 0.5 × drawdown + 0.05 × win rate",
            padding=4,
        )
        comparison_frame.grid(row=2, column=0, sticky="ew", pady=(0, 5))
        comparison_columns = (
            "name", "revision", "return", "benchmark", "alpha",
            "drawdown", "win", "trades", "score",
        )
        self._strategy_comparison_tv = ttk.Treeview(
            comparison_frame, columns=comparison_columns, show="headings", height=4,
        )
        for column, title, width in (
            ("name", "Strategy", 150), ("revision", "Rev.", 45),
            ("return", "Return", 70), ("benchmark", "Benchmark", 75),
            ("alpha", "Alpha", 65), ("drawdown", "Drawdown", 70),
            ("win", "Win rate", 65), ("trades", "Trades", 50),
            ("score", "Score", 60),
        ):
            self._strategy_comparison_tv.heading(column, text=title)
            self._strategy_comparison_tv.column(column, width=width, anchor="center")
        self._strategy_comparison_tv.pack(fill="x")
        self._strategy_comparison_tv.bind(
            "<Double-1>", self._select_strategy_from_comparison
        )
        results = ttk.Panedwindow(backtest, orient="horizontal")
        results.grid(row=3, column=0, sticky="nsew")
        self._backtest_canvas = tk.Canvas(results, background="#ffffff", height=210, highlightthickness=1, highlightbackground="#b7c0c8")
        results.add(self._backtest_canvas, weight=2)
        columns = ("day", "action", "side", "qty", "price", "pnl", "reason")
        self._backtest_trades_tv = ttk.Treeview(results, columns=columns, show="headings", height=9)
        for col, title, width in (("day", "Day", 45), ("action", "Action", 80), ("side", "Side", 55), ("qty", "Qty", 55), ("price", "Price", 70), ("pnl", "P&L", 75), ("reason", "Reason", 110)):
            self._backtest_trades_tv.heading(col, text=title)
            self._backtest_trades_tv.column(col, width=width, anchor="center")
        results.add(self._backtest_trades_tv, weight=1)

        actions = ttk.Frame(page)
        actions.grid(row=1, column=0, sticky="ew", pady=(0, 5))
        self._algo_global_loss_var = tk.StringVar(value="5")
        self._algo_global_exposure_var = tk.StringVar(value="150")
        ttk.Label(actions, text="Daily loss %").pack(side="left", padx=(12, 3))
        ttk.Entry(actions, textvariable=self._algo_global_loss_var, width=6).pack(side="left")
        ttk.Label(actions, text="Exposure %").pack(side="left", padx=(8, 3))
        ttk.Entry(actions, textvariable=self._algo_global_exposure_var, width=6).pack(side="left")
        ttk.Button(actions, text="APPLY RISK", command=self._apply_algorithm_risk).pack(side="left", padx=6)

        global_stop = ttk.Frame(actions)
        global_stop.pack(side="right")
        ttk.Label(global_stop, text="GLOBAL EMERGENCY:", foreground="#8b1a1a").pack(side="left", padx=(8, 4))
        tk.Button(
            global_stop, text="PAUSE ALL STRATEGIES", command=self._kill_trader_algorithms,
            background="#b42318", foreground="white", activebackground="#8f1c13",
            activeforeground="white", relief="flat", padx=8, pady=2,
        ).pack(side="left")
        selected_actions = ttk.Frame(actions)
        selected_actions.pack(side="right", padx=8)
        self._algo_edit_btn = ttk.Button(
            selected_actions, text="EDIT", command=self._edit_selected_algorithm
        )
        self._algo_edit_btn.pack(side="left", padx=2)
        self._algo_duplicate_btn = ttk.Button(
            selected_actions, text="DUPLICATE", command=self._duplicate_selected_algorithm
        )
        self._algo_duplicate_btn.pack(side="left", padx=2)
        self._algo_pause_btn = ttk.Button(
            selected_actions, text="PAUSE / RESUME", command=self._stop_selected_algorithm
        )
        self._algo_pause_btn.pack(side="left", padx=2)
        self._algo_archive_btn = ttk.Button(
            selected_actions, text="ARCHIVE", command=self._archive_or_restore_algorithm
        )
        self._algo_archive_btn.pack(side="left", padx=2)

        monitor = ttk.Panedwindow(page, orient="horizontal")
        monitor.grid(row=2, column=0, sticky="nsew")
        page.rowconfigure(2, weight=1)
        lists = ttk.Notebook(monitor)
        self._algorithm_lists_notebook = lists
        active_list = ttk.Frame(lists)
        archived_list = ttk.Frame(lists)
        self._algorithm_active_list_tab = active_list
        self._algorithm_archived_list_tab = archived_list
        lists.add(active_list, text="ACTIVE / PAUSED")
        lists.add(archived_list, text="ARCHIVED")
        columns = ("id", "name", "rev", "asset", "mode", "status", "budget", "tests")
        self._algorithms_tv = ttk.Treeview(
            active_list, columns=columns, show="headings", selectmode="browse", height=5,
        )
        self._archived_algorithms_tv = ttk.Treeview(
            archived_list, columns=columns, show="headings", selectmode="browse", height=5,
        )
        for tree in (self._algorithms_tv, self._archived_algorithms_tv):
            for column, title, width in (
                ("id", "#", 35), ("name", "Strategy", 135), ("rev", "Rev.", 40),
                ("asset", "Asset", 100), ("mode", "Mode", 60),
                ("status", "Status", 145), ("budget", "Budget", 55),
                ("tests", "Tests", 45),
            ):
                tree.heading(column, text=title)
                tree.column(column, width=width, anchor="center")
            tree.pack(fill="both", expand=True)
        monitor.add(lists, weight=2)
        log_frame = ttk.LabelFrame(monitor, text="Selected strategy sheet", padding=4)
        self._algorithm_log_text = tk.Text(log_frame, height=5, wrap="word", state="disabled", background="#ffffff", font=("Consolas", 8))
        self._algorithm_log_text.pack(fill="both", expand=True)
        monitor.add(log_frame, weight=1)
        self._algorithms_tv.bind(
            "<<TreeviewSelect>>",
            lambda event: self._on_algorithm_tree_select(self._algorithms_tv),
        )
        self._archived_algorithms_tv.bind(
            "<<TreeviewSelect>>",
            lambda event: self._on_algorithm_tree_select(self._archived_algorithms_tv),
        )

    def _add_algo_condition(self, section, parent, defaults=None):
        rows = self._algo_builder_rows[section]
        if len(rows) >= 5:
            return
        line = ttk.Frame(parent)
        line.pack(fill="x", pady=2)
        connector = tk.StringVar(value="AND")
        left = tk.StringVar(value=(defaults or ("MA5", ">", "MA20"))[0])
        operator = tk.StringVar(value=(defaults or ("MA5", ">", "MA20"))[1])
        right = tk.StringVar(value=(defaults or ("MA5", ">", "MA20"))[2])
        if rows:
            ttk.Combobox(line, textvariable=connector, values=("AND", "OR"), state="readonly", width=5).pack(side="left", padx=(0, 3))
        else:
            ttk.Label(line, text="IF", width=7).pack(side="left")
        indicators = ("MA5", "MA10", "MA20", "MA30", "RSI14", "MOM5", "MOM20")
        ttk.Combobox(line, textvariable=left, values=indicators, state="readonly", width=7).pack(side="left")
        ttk.Combobox(line, textvariable=operator, values=(">", ">=", "<", "<="), state="readonly", width=4).pack(side="left", padx=3)
        ttk.Combobox(line, textvariable=right, values=indicators, width=8).pack(side="left")
        item = {"frame": line, "connector": connector, "left": left, "operator": operator, "right": right}
        rows.append(item)
        ttk.Button(line, text="×", width=2, command=lambda: self._remove_algo_condition(section, item)).pack(side="left", padx=3)

    def _remove_algo_condition(self, section, item):
        rows = self._algo_builder_rows[section]
        if len(rows) <= 1:
            return
        if item is rows[0]:
            replacement = rows[1]
            for key in ("left", "operator", "right"):
                item[key].set(replacement[key].get())
            replacement["frame"].destroy()
            rows.remove(replacement)
            return
        item["frame"].destroy()
        rows.remove(item)

    def _generate_algorithm_code(self):
        sections = {
            "entry_long": "entry long when:", "exit_long": "exit long when:",
            "entry_short": "entry short when:", "exit_short": "exit short when:",
        }
        lines = [f'strategy "{self._algo_name_var.get().strip() or "Strategy"}"']
        try:
            asset_type, ticker = self._selected_trader_symbol()
            lines.append(f"asset {asset_type}:{ticker}")
        except Exception:
            pass
        for key, title in sections.items():
            if not self._algo_builder_enabled[key].get():
                continue
            lines.extend(("", title))
            for index, item in enumerate(self._algo_builder_rows[key]):
                prefix = "" if index == 0 else item["connector"].get().lower() + " "
                lines.append(f"    {prefix}{item['left'].get()} {item['operator'].get()} {item['right'].get()}")
        lines.extend(("", "position:", f"    capital = {self._algo_budget_var.get()}%"))
        for key, variable in (("stop_loss", self._algo_stop_var), ("take_profit", self._algo_take_var), ("trailing_stop", self._algo_trailing_var)):
            if variable.get().strip():
                lines.append(f"    {key} = {variable.get().strip()}%")
        if self._algo_holding_var.get().strip():
            lines.append(f"    max_holding_days = {self._algo_holding_var.get().strip()}")
        self._set_algorithm_code("\n".join(lines))
        self._validate_algorithm_code()

    def _load_algorithm_template(self):
        try:
            asset_type, ticker = self._selected_trader_symbol()
            asset_line = f"asset {asset_type}:{ticker}\n"
        except Exception:
            asset_line = ""
        self._set_algorithm_code(
            'strategy "Momentum prudent"\n'
            + asset_line + '\n'
            'entry long when:\n    MA5 > MA20\n    and RSI14 < 70\n\n'
            'exit long when:\n    MA5 < MA20\n    or RSI14 > 80\n\n'
            'entry short when:\n    MA5 < MA20\n    and RSI14 > 30\n\n'
            'exit short when:\n    MA5 > MA20\n    or RSI14 < 20\n\n'
            'position:\n    capital = 3%\n    stop_loss = 5%\n'
            '    take_profit = 10%\n    trailing_stop = 4%\n    max_holding_days = 30'
        )

    def _algorithm_code(self):
        return self._algo_code_text.get("1.0", "end-1c")

    def _set_algorithm_code(self, code):
        self._algo_code_text.delete("1.0", "end")
        self._algo_code_text.insert("1.0", code)
        self._highlight_algorithm_code()

    def _highlight_algorithm_code(self, _event=None):
        text = self._algorithm_code()
        for tag in ("keyword", "section", "number", "comment"):
            self._algo_code_text.tag_remove(tag, "1.0", "end")
        patterns = (
            ("section", r"(?im)^(entry long when:|exit long when:|entry short when:|exit short when:|position:)$"),
            ("keyword", r"(?i)\b(strategy|asset|and|or|capital|stop_loss|take_profit|trailing_stop|max_holding_days)\b"),
            ("number", r"\b\d+(?:\.\d+)?%?\b"), ("comment", r"(?m)#.*$"),
        )
        for tag, pattern in patterns:
            for match in re.finditer(pattern, text):
                self._algo_code_text.tag_add(tag, f"1.0+{match.start()}c", f"1.0+{match.end()}c")
        line_count = max(1, text.count("\n") + 1)
        self._algo_line_numbers.configure(state="normal")
        self._algo_line_numbers.delete("1.0", "end")
        self._algo_line_numbers.insert("1.0", "\n".join(map(str, range(1, line_count + 1))))
        self._algo_line_numbers.configure(state="disabled")

    def _validate_algorithm_code(self):
        try:
            self.game.trader.parse_strategy(self._algorithm_code())
            self._algo_validation_var.set("✓ Valid strategy")
            return True
        except Exception as exc:
            self._algo_validation_var.set(f"✗ {exc}")
            return False

    def _draw_backtest_chart(self, result):
        canvas = self._backtest_canvas
        canvas.delete("all")
        canvas.update_idletasks()
        width, height = max(420, canvas.winfo_width()), max(190, canvas.winfo_height())
        palette = (
            "#1261a0", "#d95f02", "#2ca02c", "#9467bd", "#c62828",
            "#00838f", "#8c6d31", "#e377c2", "#5f6b73", "#6a994e",
        )
        tested = [
            strategy for strategy in self.game.trader.algorithms
            if strategy.backtest_history
        ][-10:]
        curve_specs = []
        for index, strategy in enumerate(tested):
            latest = strategy.backtest_history[-1]
            curve = latest.get("equity_curve", [])
            if curve:
                base = float(curve[0][1]) or 1.0
                curve_specs.append((
                    f"{strategy.name} #{strategy.id}",
                    [(int(day), float(value) / base * 100.0) for day, value in curve],
                    palette[index % len(palette)], strategy.id == result.get("strategy_id"),
                ))
        benchmark = result.get("benchmark_curve", [])
        if benchmark:
            base = float(benchmark[0][1]) or 1.0
            curve_specs.append((
                f"Benchmark {result['benchmark_budget_pct']:.1f}%",
                [(int(day), float(value) / base * 100.0) for day, value in benchmark],
                "#8c969f", False,
            ))
        if not curve_specs:
            canvas.create_text(width / 2, height / 2, text="No saved backtest yet.", fill="#66727e")
            return
        values = [value for _label, curve, _color, _selected in curve_specs for _day, value in curve]
        days = [day for _label, curve, _color, _selected in curve_specs for day, _value in curve]
        low, high = min(values), max(values)
        spread = max(1.0, high - low)
        minimum_day, maximum_day = min(days), max(days)
        legend_rows = max(1, math.ceil(len(curve_specs) / 4))
        left, top, right, bottom = 48, 20 + legend_rows * 16, width - 15, height - 30
        canvas.create_rectangle(left, top, right, bottom, outline="#d8dee4")
        for fraction in (0, .5, 1):
            y = bottom - (bottom - top) * fraction
            canvas.create_line(left, y, right, y, fill="#edf0f2")
            canvas.create_text(left - 5, y, text=f"{low + spread * fraction:.1f}", anchor="e", fill="#66727e", font=("Segoe UI", 8))
        for label, curve, color, selected in curve_specs:
            points = []
            for day, value in curve:
                x = left + (right - left) * (day - minimum_day) / max(1, maximum_day - minimum_day)
                y = bottom - (bottom - top) * (value - low) / spread
                points.extend((x, y))
            if len(points) >= 4:
                canvas.create_line(
                    *points, fill=color, width=3 if selected else 2, smooth=False,
                    dash=(5, 3) if label.startswith("Benchmark") else (),
                )
        canvas.create_text(left - 5, top - 6, text="Index", anchor="e", fill="#66727e", font=("Segoe UI", 8))
        canvas.create_text(left, height - 12, text=f"Day {minimum_day}", anchor="w", fill="#66727e")
        canvas.create_text(right, height - 12, text=f"Day {maximum_day}", anchor="e", fill="#66727e")
        legend_x, legend_y = left, 13
        for index, (label, _curve, color, selected) in enumerate(curve_specs):
            if index and index % 4 == 0:
                legend_x, legend_y = left, legend_y + 16
            canvas.create_line(legend_x, legend_y, legend_x + 18, legend_y, fill=color, width=3 if selected else 2)
            canvas.create_text(legend_x + 23, legend_y, text=label, anchor="w", fill=color, font=("Segoe UI", 8, "bold" if selected else "normal"))
            legend_x += min(190, 45 + len(label) * 6)

    def _selected_trader_symbol(self):
        asset_type = self._trader_type_var.get()
        ticker = self._trader_ticker_var.get()
        if not asset_type or ticker not in self.game.market.assets.get(asset_type, {}):
            raise ValueError("Select a valid asset in the Trader Desk first")
        return asset_type, ticker

    @staticmethod
    def _optional_positive_float(value):
        text = str(value).strip()
        if not text:
            return None
        number = float(text)
        if number <= 0:
            raise ValueError("Prices must be positive")
        return number

    def _create_trader_protection(self):
        try:
            asset_type, ticker = self._selected_trader_symbol()
            method = (
                self.game.trader.place_short_protection
                if self._tool_position_side_var.get() == "SHORT POSITION"
                else self.game.trader.place_protection
            )
            method(
                self.game, asset_type, ticker, int(self._tool_qty_var.get()),
                self._optional_positive_float(self._tool_stop_var.get()),
                self._optional_positive_float(self._tool_take_var.get()),
            )
            self._autosave()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror("Protection order", str(exc), parent=self._trader_tools_popup)

    def _create_advanced_order(self):
        try:
            asset_type, ticker = self._selected_trader_symbol()
            kind = self._advanced_kind_var.get()
            current = self.game.market.quote(asset_type, ticker)
            trigger = self._optional_positive_float(self._advanced_trigger_var.get())
            if kind == "TRAILING_STOP":
                trigger = current
            if trigger is None:
                raise ValueError("Enter a trigger price")
            duration = int(self._advanced_expiry_var.get())
            parts = max(1, int(self._advanced_split_var.get()))
            if parts > 1:
                if kind == "TRAILING_STOP":
                    raise ValueError("Trailing stops cannot be split; use one order")
                self.game.trader.place_split_orders(
                    self.game, kind, asset_type, ticker,
                    int(self._tool_qty_var.get()), trigger, parts,
                    expires_day=self.game.market.day + max(1, duration),
                )
            else:
                self.game.trader.place_order(
                    self.game, kind, asset_type, ticker, int(self._tool_qty_var.get()),
                    trigger, expires_day=self.game.market.day + max(1, duration),
                    trailing_pct=(float(self._advanced_trailing_var.get()) if kind == "TRAILING_STOP" else None),
                )
            self._autosave()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror("Advanced order", str(exc), parent=self._trader_tools_popup)

    def _cancel_trader_order(self):
        selected = self._trader_orders_tv.selection()
        if not selected:
            return
        try:
            self.game.trader.cancel_order(int(selected[0]))
            self._autosave()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror("Cancel order", str(exc), parent=self._trader_tools_popup)

    def _execute_financing_action(self, action):
        try:
            asset_type, ticker = self._selected_trader_symbol()
            qty = int(self._finance_qty_var.get())
            if action == "SHORT":
                info = self.game.short_player_position(asset_type, ticker, qty)
            elif action == "COVER":
                info = self.game.cover_player_position(asset_type, ticker, qty)
            else:
                info = self.game.margin_buy_player(asset_type, ticker, qty)
            self._emit_ok(f"{action} {qty:,} {asset_type}:{ticker} @ ${info['exec_price']:,.2f}")
            self._push_equity_point()
            self._autosave()
            self._refresh_all_financial_views()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror(action, str(exc), parent=self._trader_tools_popup)

    def _repay_trader_margin(self):
        try:
            paid = self.game.portfolio.repay_margin(float(self._margin_repay_var.get()))
            self._emit_ok(f"MARGIN REPAYMENT ${paid:,.2f}")
            self._autosave()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror("Margin repayment", str(exc), parent=self._trader_tools_popup)

    def _start_trader_algorithm(self, force_paper=False):
        try:
            asset_type, ticker = self._selected_trader_symbol()
            if not self._validate_algorithm_code():
                raise ValueError(self._algo_validation_var.get())
            editing_id = getattr(self, "_editing_algorithm_id", None)
            if editing_id is None:
                strategy = self.game.trader.add_algorithm(
                    self.game, self._algo_name_var.get(), asset_type, ticker,
                    self._algorithm_code(), float(self._algo_budget_var.get()),
                    int(self._algo_orders_var.get()), float(self._algo_loss_var.get()),
                    True if force_paper else self._algo_paper_var.get(),
                )
            else:
                strategy = self.game.trader.update_algorithm(
                    self.game, editing_id, self._algo_name_var.get(), asset_type, ticker,
                    self._algorithm_code(), float(self._algo_budget_var.get()),
                    int(self._algo_orders_var.get()), float(self._algo_loss_var.get()),
                    True if force_paper else self._algo_paper_var.get(),
                )
                self._cancel_algorithm_edit(clear_selection=False)
            self._selected_algorithm_id = strategy.id
            self._autosave()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror("Algorithm", str(exc), parent=self._trader_tools_popup)

    def _backtest_trader_algorithm(self):
        try:
            strategy = self._selected_algorithm_strategy()
            if strategy is None:
                raise ValueError("Select a saved strategy in the table before backtesting")
            start_text = self._backtest_start_var.get().strip()
            end_text = self._backtest_end_var.get().strip()
            result = self.game.trader.backtest_strategy(
                self.game, strategy.id,
                start_day=int(start_text) if start_text else None,
                end_day=int(end_text) if end_text else None,
                initial_capital=float(self._backtest_capital_var.get()),
                include_costs=self._backtest_costs_var.get(),
            )
            self._selected_algorithm_id = strategy.id
            self._render_backtest_result(result)
            self._autosave()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror("Backtest", str(exc), parent=self._trader_tools_popup)

    def _selected_algorithm_strategy(self):
        strategy_id = None
        for tree in (
            self._algorithms_tv,
            getattr(self, "_archived_algorithms_tv", None),
        ):
            if tree is not None and tree.selection():
                strategy_id = int(tree.selection()[0])
                break
        if strategy_id is None and getattr(self, "_selected_algorithm_id", None) is not None:
            strategy_id = int(self._selected_algorithm_id)
        return next(
            (item for item in self.game.trader.algorithms if item.id == strategy_id),
            None,
        )

    def _on_algorithm_tree_select(self, source):
        if not source.selection():
            return
        other = (
            self._archived_algorithms_tv
            if source is self._algorithms_tv else self._algorithms_tv
        )
        other.selection_remove(*other.selection())
        self._selected_algorithm_id = int(source.selection()[0])
        self._show_selected_algorithm_log()

    def _edit_selected_algorithm(self):
        strategy = self._selected_algorithm_strategy()
        if strategy is None:
            return
        if strategy.managed_side:
            messagebox.showerror(
                "Edit strategy",
                "Close the strategy's managed position before editing it.",
                parent=self._trader_tools_popup,
            )
            return
        self._editing_algorithm_id = strategy.id
        self._algo_name_var.set(strategy.name)
        self._algo_budget_var.set(f"{strategy.budget_pct:g}")
        self._algo_orders_var.set(str(strategy.max_orders_per_day))
        self._algo_loss_var.set(f"{strategy.max_loss_pct:g}")
        self._algo_paper_var.set(strategy.paper)
        self._trader_type_var.set(strategy.asset_type)
        self._refresh_trader_tickers()
        self._trader_ticker_var.set(strategy.ticker)
        self._set_algorithm_code(strategy.code)
        try:
            position = self.game.trader.parse_strategy(strategy.code)["position"]
            self._algo_stop_var.set("" if position["stop_loss_pct"] is None else f"{position['stop_loss_pct']:g}")
            self._algo_take_var.set("" if position["take_profit_pct"] is None else f"{position['take_profit_pct']:g}")
            self._algo_trailing_var.set("" if position["trailing_stop_pct"] is None else f"{position['trailing_stop_pct']:g}")
            self._algo_holding_var.set("" if position["max_holding_days"] is None else str(position["max_holding_days"]))
        except ValueError:
            pass
        self._algo_start_btn.configure(text=f"SAVE REVISION #{strategy.revision + 1}")
        self._algo_cancel_edit_btn.configure(state="normal")
        self._algorithm_lab_notebook.select(self._algorithm_editor_tab)
        self._algo_validation_var.set(
            f"Editing {strategy.name} #{strategy.id} · current revision {strategy.revision}"
        )

    def _cancel_algorithm_edit(self, clear_selection=True):
        self._editing_algorithm_id = None
        self._algo_start_btn.configure(text="START STRATEGY")
        self._algo_cancel_edit_btn.configure(state="disabled")
        if clear_selection:
            self._algo_validation_var.set("Edit cancelled. The saved strategy was not changed.")

    def _duplicate_selected_algorithm(self):
        strategy = self._selected_algorithm_strategy()
        if strategy is None:
            return
        duplicate = self.game.trader.duplicate_algorithm(self.game, strategy.id)
        self._selected_algorithm_id = duplicate.id
        self._autosave()
        self._refresh_trader_tools()

    def _archive_or_restore_algorithm(self):
        strategy = self._selected_algorithm_strategy()
        if strategy is None:
            return
        try:
            if strategy.archived:
                self.game.trader.restore_algorithm(self.game, strategy.id)
            else:
                self.game.trader.archive_algorithm(self.game, strategy.id)
            self._selected_algorithm_id = strategy.id
            self._autosave()
            self._refresh_trader_tools()
        except Exception as exc:
            messagebox.showerror(
                "Strategy archive", str(exc), parent=self._trader_tools_popup
            )

    def _render_backtest_result(self, result):
        self._algo_result_var.set(
            f"{result.get('strategy_name', 'Strategy')}   |   "
            f"${result['start_value']:,.0f} → ${result['final_value']:,.0f}   "
            f"{result['return_pct']:+.2f}% vs buy & hold {result['benchmark_return_pct']:+.2f}% "
            f"({result['benchmark_budget_pct']:.1f}% budget)   |   "
            f"drawdown {result['max_drawdown_pct']:.2f}%   |   "
            f"{result['trades']} trades · win rate {result['win_rate_pct']:.1f}%"
        )
        self._backtest_trades_tv.delete(*self._backtest_trades_tv.get_children())
        for index, trade in enumerate(result.get("trade_log", [])):
            self._backtest_trades_tv.insert("", "end", iid=str(index), values=(
                trade["day"], trade["action"], trade["side"], f"{trade['qty']:,}",
                f"${trade['price']:,.2f}", f"${trade['pnl']:+,.2f}", trade["reason"],
            ))
        self._draw_backtest_chart(result)

    @staticmethod
    def _strategy_backtest_score(result):
        alpha = result["return_pct"] - result["benchmark_return_pct"]
        return alpha - 0.5 * result["max_drawdown_pct"] + 0.05 * result["win_rate_pct"]

    def _refresh_strategy_comparison(self):
        tree = self._strategy_comparison_tv
        tree.delete(*tree.get_children())
        ranked = []
        for strategy in self.game.trader.algorithms:
            if not strategy.backtest_history:
                continue
            result = strategy.backtest_history[-1]
            ranked.append((self._strategy_backtest_score(result), strategy, result))
        for score, strategy, result in sorted(ranked, key=lambda item: item[0], reverse=True):
            alpha = result["return_pct"] - result["benchmark_return_pct"]
            label = strategy.name + (" [archived]" if strategy.archived else "")
            tree.insert("", "end", iid=str(strategy.id), values=(
                label, result.get("strategy_revision", strategy.revision),
                f"{result['return_pct']:+.2f}%",
                f"{result['benchmark_return_pct']:+.2f}%",
                f"{alpha:+.2f}%", f"{result['max_drawdown_pct']:.2f}%",
                f"{result['win_rate_pct']:.1f}%", result["trades"], f"{score:+.2f}",
            ))

    def _select_strategy_from_comparison(self, event):
        item = self._strategy_comparison_tv.identify_row(event.y)
        if not item:
            return
        self._selected_algorithm_id = int(item)
        strategy = next(
            (candidate for candidate in self.game.trader.algorithms
             if candidate.id == self._selected_algorithm_id),
            None,
        )
        if strategy is None:
            return
        target = self._archived_algorithms_tv if strategy.archived else self._algorithms_tv
        other = self._algorithms_tv if strategy.archived else self._archived_algorithms_tv
        self._algorithm_lists_notebook.select(
            self._algorithm_archived_list_tab
            if strategy.archived else self._algorithm_active_list_tab
        )
        other.selection_remove(*other.selection())
        if target.exists(item):
            target.selection_set(item)
            target.focus(item)
            target.see(item)
        self._show_selected_algorithm_log()

    def _kill_trader_algorithms(self):
        if not messagebox.askyesno(
            "Global strategy pause",
            "Pause every active strategy?\n\nNo strategy, code or backtest will be deleted.",
            parent=self._trader_tools_popup,
        ):
            return
        self.game.trader.kill_switch()
        self._autosave()
        self._refresh_trader_tools()

    def _apply_algorithm_risk(self):
        try:
            loss = float(self._algo_global_loss_var.get())
            exposure = float(self._algo_global_exposure_var.get())
            if not 0.5 <= loss <= 20:
                raise ValueError("Daily loss limit must be between 0.5% and 20%")
            if not 10 <= exposure <= 150:
                raise ValueError("Algorithm exposure limit must be between 10% and 150%")
            self.game.trader.max_daily_loss_pct = loss
            self.game.trader.max_gross_exposure_pct = exposure
            self._autosave()
            self._algo_result_var.set(
                f"Global risk: daily loss {loss:.1f}% · exposure {exposure:.0f}%"
            )
        except Exception as exc:
            messagebox.showerror("Algorithm risk", str(exc), parent=self._trader_tools_popup)

    def _stop_selected_algorithm(self):
        strategy = self._selected_algorithm_strategy()
        if strategy:
            if strategy.archived:
                messagebox.showinfo(
                    "Archived strategy",
                    "Restore this strategy before resuming it.",
                    parent=self._trader_tools_popup,
                )
                return
            if strategy.active:
                strategy.active = False
                strategy.paused_reason = "Stopped manually"
            else:
                maximum = 3 if self.game.progression.has_capability("quant_infrastructure") else 1
                active = sum(
                    item.active and not item.archived
                    for item in self.game.trader.algorithms
                )
                if active >= maximum:
                    messagebox.showerror(
                        "Algorithm", f"Only {maximum} active algorithm(s) are allowed.",
                        parent=self._trader_tools_popup,
                    )
                    return
                strategy.active = True
                strategy.paused_reason = ""
                strategy.reference_value = self.game.portfolio.value(self.game.market)
            self._autosave()
            self._refresh_trader_tools()

    def _show_selected_algorithm_log(self, _event=None):
        strategy = self._selected_algorithm_strategy()
        if strategy:
            self._selected_algorithm_id = strategy.id
            self._backtest_selected_var.set(
                f"Selected: {strategy.name} #{strategy.id} · {strategy.symbol}"
            )
            state = "ACTIVE" if strategy.active else f"PAUSED — {strategy.paused_reason}"
            position = (
                f"{strategy.managed_side} {strategy.managed_qty:,} @ ${strategy.entry_price:,.2f}"
                if strategy.managed_side else "Flat"
            )
            lines = [
                f"{strategy.name}  [#{strategy.id}]  · revision {strategy.revision}",
                f"Asset: {strategy.symbol}    Mode: {'PAPER' if strategy.paper else 'LIVE'}    Status: {'ARCHIVED' if strategy.archived else state}",
                f"Budget cap: {strategy.budget_pct:.1f}%    Orders/day: {strategy.max_orders_per_day}    Loss limit: {strategy.max_loss_pct:.1f}%",
                f"Managed position: {position}",
                "",
                "STRATEGY CODE",
                strategy.code,
                "",
                f"BACKTEST HISTORY ({len(strategy.backtest_history)})",
            ]
            if strategy.backtest_history:
                for test in reversed(strategy.backtest_history[-8:]):
                    lines.append(
                        f"Day {test.get('run_day', '?')} · period {test['start_day']}–{test['end_day']} · "
                        f"revision {test.get('strategy_revision', '?')} · "
                        f"return {test['return_pct']:+.2f}% vs {test['benchmark_return_pct']:+.2f}% · "
                        f"DD {test['max_drawdown_pct']:.2f}% · win {test['win_rate_pct']:.1f}% · "
                        f"{test['trades']} trades"
                    )
                self._render_backtest_result(strategy.backtest_history[-1])
            else:
                lines.append("No backtest saved for this strategy yet.")
                self._algo_result_var.set(
                    f"{strategy.name}: no saved backtest. Configure the period and click BACKTEST SELECTED."
                )
                self._backtest_trades_tv.delete(*self._backtest_trades_tv.get_children())
                self._backtest_canvas.delete("all")
            lines.extend(("", "RECENT EXECUTION LOG"))
            lines.extend(strategy.log[-10:] or ["No execution yet."])
        else:
            self._backtest_selected_var.set("Select a saved strategy in the table below.")
            lines = self.game.trader.activity[-20:]
        self._algorithm_log_text.configure(state="normal")
        self._algorithm_log_text.delete("1.0", "end")
        self._algorithm_log_text.insert("1.0", "\n".join(lines) or "No execution yet.")
        self._algorithm_log_text.configure(state="disabled")

    def _refresh_trader_tools(self):
        popup = getattr(self, "_trader_tools_popup", None)
        try:
            if popup is None or not popup.winfo_exists():
                return
        except Exception:
            return
        asset_type, ticker = self._selected_trader_symbol()
        price = self.game.market.quote(asset_type, ticker)
        margin = self.game.margin_status()
        self._trader_tools_status_var.set(
            f"Selected: {asset_type}:{ticker} @ ${price:,.2f}   |   "
            f"Portfolio ${margin['equity']:,.2f}   |   Leverage {margin['leverage']:.2f}x   |   "
            f"Margin debt ${margin['margin_debt']:,.2f}"
        )
        self._create_protection_btn.configure(
            state="normal" if self.game.progression.has_capability("protective_orders") else "disabled"
        )
        self._create_advanced_btn.configure(
            state="normal" if self.game.progression.has_capability("advanced_orders") else "disabled"
        )
        self._short_btn.configure(
            state="normal" if self.game.progression.has_capability("short_selling") else "disabled"
        )
        self._cover_btn.configure(state=self._short_btn.cget("state"))
        self._margin_buy_btn.configure(
            state="normal" if self.game.progression.has_capability("margin_account") else "disabled"
        )
        self._margin_repay_btn.configure(state=self._margin_buy_btn.cget("state"))
        self._algo_start_btn.configure(
            state="normal" if self.game.progression.has_capability("algorithm_lab") else "disabled"
        )
        self._algo_backtest_btn.configure(
            state="normal" if self.game.progression.has_capability("quant_infrastructure") else "disabled"
        )
        self._trader_finance_var.set(
            f"SELL SHORT: borrowed units are sold now. To close the position, BUY BACK those units "
            f"and return them. Maximum short exposure 50% of equity; proceeds stay locked; borrow cost 3%/year.\n"
            f"MARGIN: maximum gross exposure 1.50x; financing 8%/year; "
            f"maintenance ratio 25%.\nCurrent exposure ${margin['gross_exposure']:,.2f}; "
            f"room ${margin['exposure_room']:,.2f}; collateral ${self.game.portfolio.short_collateral:,.2f}."
        )
        tree = self._trader_orders_tv
        tree.delete(*tree.get_children())
        for order in reversed(self.game.trader.orders[-100:]):
            tree.insert(
                "", "end", iid=str(order.id), values=(
                    order.id, order.status, order.kind, order.symbol, f"{order.qty:,}",
                    f"${order.trigger_price:,.2f}", order.expires_day or "GTC", order.message,
                ),
            )
        tree = self._short_positions_tv
        tree.delete(*tree.get_children())
        for symbol, (kind, qty) in self.game.portfolio.short_positions.items():
            price = self.game.market.quote(kind, symbol)
            average = self.game.portfolio.avg_short_price.get(symbol, price)
            tree.insert("", "end", values=(
                f"{kind}:{symbol}", f"{qty:,}", f"${average:,.2f}", f"${price:,.2f}",
                f"${(average - price) * qty:+,.2f}", f"${self.game.portfolio.short_collateral:,.2f}",
            ))
        active_tree = self._algorithms_tv
        archived_tree = self._archived_algorithms_tv
        selected_id = getattr(self, "_selected_algorithm_id", None)
        for candidate_tree in (active_tree, archived_tree):
            if candidate_tree.selection():
                selected_id = int(candidate_tree.selection()[0])
                break
        active_tree.delete(*active_tree.get_children())
        archived_tree.delete(*archived_tree.get_children())
        for strategy in self.game.trader.algorithms:
            status = "ACTIVE" if strategy.active else f"PAUSED — {strategy.paused_reason}"
            if strategy.legacy:
                status = "LEGACY · " + status
            if strategy.managed_side:
                status += f" · {strategy.managed_side} {strategy.managed_qty:,}"
            if strategy.paper:
                paper_price = self.game.market.quote(strategy.asset_type, strategy.ticker)
                status += f" · ${strategy.paper_cash + strategy.paper_qty * paper_price:,.0f}"
            target_tree = archived_tree if strategy.archived else active_tree
            target_tree.insert("", "end", iid=str(strategy.id), values=(
                strategy.id, strategy.name, strategy.revision, strategy.symbol,
                "PAPER" if strategy.paper else "LIVE",
                "ARCHIVED" if strategy.archived else status,
                f"{strategy.budget_pct:.1f}%", len(strategy.backtest_history),
            ))
        selected_strategy = next(
            (item for item in self.game.trader.algorithms if item.id == selected_id),
            None,
        )
        if selected_strategy is not None:
            target_tree = archived_tree if selected_strategy.archived else active_tree
            if target_tree.exists(str(selected_id)):
                target_tree.selection_set(str(selected_id))
                target_tree.focus(str(selected_id))
                target_tree.see(str(selected_id))
                self._algorithm_lists_notebook.select(
                    self._algorithm_archived_list_tab
                    if selected_strategy.archived else self._algorithm_active_list_tab
                )
        selected_strategy = self._selected_algorithm_strategy()
        self._algo_backtest_btn.configure(
            state=(
                "normal"
                if self.game.progression.has_capability("quant_infrastructure")
                and selected_strategy is not None
                else "disabled"
            )
        )
        selection_state = "normal" if selected_strategy is not None else "disabled"
        self._algo_edit_btn.configure(state=selection_state)
        self._algo_duplicate_btn.configure(state=selection_state)
        self._algo_archive_btn.configure(
            state=selection_state,
            text=(
                "RESTORE" if selected_strategy is not None and selected_strategy.archived
                else "ARCHIVE"
            ),
        )
        self._algo_pause_btn.configure(
            state=(
                "normal"
                if selected_strategy is not None and not selected_strategy.archived
                else "disabled"
            ),
            text=(
                "PAUSE" if selected_strategy is not None and selected_strategy.active
                else "RESUME"
            ),
        )
        self._refresh_strategy_comparison()
        self._show_selected_algorithm_log()

    def _build_bank_page(self):
        page = ttk.Frame(self.container, padding=8)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        self.pages["bank"] = page

        # Header
        hdr = ttk.Frame(page); hdr.grid(row=0, column=0, sticky="ew", pady=(0,6))
        ttk.Label(hdr, text="Bank — Savings & Loan", font=("Segoe UI", 12, "bold")).pack(side="left")
        ttk.Button(hdr, text="Dashboard", command=lambda: self._show("dashboard")).pack(side="right", padx=4)
        ttk.Button(hdr, text="Refresh", command=self._refresh_bank_page).pack(side="right")

        body = ttk.Frame(page); body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1); body.columnconfigure(1, weight=1)

        # ---- Affichage du cash en haut, sur 2 colonnes
        self._bank_cash_info = tk.StringVar(value="Cash : ...")
        ttk.Label(body, textvariable=self._bank_cash_info, font=("Segoe UI", 10, "bold"), foreground="#005f00")\
            .grid(row=0, column=0, columnspan=2, pady=(0,8))

        # ---- Colonne gauche : Livret A
        lf_livret = ttk.LabelFrame(body, text="Savings Account")
        lf_livret.grid(row=1, column=0, sticky="nsew", padx=(0,6))
        self._livret_info = tk.StringVar(value="...")
        ttk.Label(lf_livret, textvariable=self._livret_info, anchor="w")\
            .grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(8,4))

        ttk.Label(lf_livret, text="Amount").grid(row=1, column=0, padx=8, pady=4, sticky="e")
        self._livret_amt = tk.StringVar(value="100")
        ttk.Entry(lf_livret, textvariable=self._livret_amt, width=12)\
            .grid(row=1, column=1, padx=8, pady=4, sticky="w")

        ttk.Button(lf_livret, text="Deposit", command=self._ui_deposit_livret)\
            .grid(row=2, column=0, padx=8, pady=6, sticky="e")
        ttk.Button(lf_livret, text="Withdraw", command=self._ui_withdraw_livret)\
            .grid(row=2, column=1, padx=8, pady=6, sticky="w")

        # ---- Colonne droite : Loan
        lf_loan = ttk.LabelFrame(body, text="Loan")
        lf_loan.grid(row=1, column=1, sticky="nsew", padx=(6,0))
        self._loan_info = tk.StringVar(value="...")
        ttk.Label(lf_loan, textvariable=self._loan_info, anchor="w")\
            .grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(8,4))

        ttk.Label(lf_loan, text="Amount").grid(row=1, column=0, padx=8, pady=4, sticky="e")
        self._loan_amt = tk.StringVar(value="100")
        ttk.Entry(lf_loan, textvariable=self._loan_amt, width=12)\
            .grid(row=1, column=1, padx=8, pady=4, sticky="w")

        ttk.Button(lf_loan, text="Borrow", command=self._ui_take_loan)\
            .grid(row=2, column=0, padx=8, pady=6, sticky="e")
        ttk.Button(lf_loan, text="Repay", command=self._ui_repay_loan)\
            .grid(row=2, column=1, padx=8, pady=6, sticky="w")

    def _refresh_bank_page(self):
        pf = self.game.portfolio
        self._bank_cash_info.set(f"💵 Available cash : {pf.cash:,.2f}")
        self._livret_info.set(f"Balance: {pf.livret_a:,.2f}   |   Rate: {pf.livret_rate_annual*100:.2f}%/y")
        self._loan_info.set(f"Outstanding: {pf.loan_balance:,.2f}   |   Rate: {pf.get_loan_rate()*100:.2f}%/y   |   Loan limit: {pf.loan_limit:,.2f}   ")

    def _ui_deposit_livret(self):
        try:
            amt = float(self._livret_amt.get())
            before = self.game.portfolio.livret_a
            self.game.portfolio.deposit_livret(amt)
            moved = self.game.portfolio.livret_a - before
            self._print_to_log(f"Deposited {moved:.2f} into Livret A")
            self._refresh_bank_page()
            self._tick()
            self._autosave()
            messagebox.showinfo(
                "Deposit confirmed",
                f"${moved:,.2f} was deposited into the savings account.",
                parent=self.root,
            )
        except Exception as e:
            messagebox.showerror("Deposit", str(e))

    def _ui_withdraw_livret(self):
        try:
            amt = float(self._livret_amt.get())
            before = self.game.portfolio.livret_a
            self.game.portfolio.withdraw_livret(amt)
            moved = before - self.game.portfolio.livret_a
            self._print_to_log(f"Withdrew {moved:.2f} from Livret A")
            self._refresh_bank_page()
            self._tick()
            self._autosave()
            messagebox.showinfo(
                "Withdrawal confirmed",
                f"${moved:,.2f} was returned to your available cash.",
                parent=self.root,
            )
        except Exception as e:
            messagebox.showerror("Withdraw", str(e))

    def _ui_take_loan(self):
        try:
            amt = float(self._loan_amt.get())
            self.game.portfolio.take_loan(amt)
            self._print_to_log(f"Took loan {amt:.2f}")
            self._refresh_bank_page()
            self._tick()
            self._autosave()
            messagebox.showinfo(
                "Loan confirmed",
                f"You borrowed ${amt:,.2f}. Interest now accrues every day.",
                parent=self.root,
            )
        except Exception as e:
            messagebox.showerror("Borrow", str(e))

    def _ui_repay_loan(self):
        try:
            amt = float(self._loan_amt.get())
            before = self.game.portfolio.loan_balance
            self.game.portfolio.repay_loan(amt)
            paid = before - self.game.portfolio.loan_balance
            self._print_to_log(f"Repaid {paid:.2f}")
            self._refresh_bank_page()
            self._tick()
            self._autosave()
            messagebox.showinfo(
                "Repayment confirmed",
                f"${paid:,.2f} was applied to your outstanding loan.",
                parent=self.root,
            )
        except Exception as e:
            messagebox.showerror("Repay", str(e))

    def _restart_game(self):

        # stoppe auto-next s’il était actif
        self._auto_running = False
        if getattr(self, "_auto_after_id", None):
            try:
                self.root.after_cancel(self._auto_after_id)
            except Exception:
                pass
            self._auto_after_id = None
        self._update_auto_widgets()  # 🔄 met à jour le bouton auto


        # Réinitialise tout ce qu'on a besoin pour recommencer une partie proprement
        self.start_cash_var.set(str(int(DEFAULT_START_CASH)))
        self._open_btn.configure(state="normal")
        self.seed_var.set("")
        self.asset_var.set("")
        self.qty_var.set(1)

        # Reset logique du jeu
        self.game.reset_game()
        self._session_started = False
        self._active_save_slot = None
        self.game.save_store = None
        self._refresh_menu_save_buttons()


        # Reset graphique / historique
        self.equity_curve.clear()
        self.asset_hist.clear()
        self.stats_var.set("Stats...")
        self.pos_var.set("Positions...")

        # Supprime et reconstruit la page dashboard pour éviter erreurs canvas
        if "dashboard" in self.pages:
            self.pages["dashboard"].destroy()
            del self.pages["dashboard"]
        self._build_dashboard_page()

        # Supprime objets overlay pour éviter les erreurs de coordonnées
        self._overlay_created = False
        self._chart_state = None

        # Retour au menu
        self._show("menu")
        self.root.update_idletasks()
        self._print_to_log("Nouvelle partie : veuillez entrer les paramètres.")


    def _show(self, name: str):
        """Affiche la page 'name' et cache les autres."""
        for n, frame in self.pages.items():
            frame.grid_remove()
        self.pages[name].grid(row=0, column=0, sticky="nsew")
        self._current_page = name

    def run(self):
        self.root.mainloop()
