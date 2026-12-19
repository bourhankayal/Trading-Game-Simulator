# Trade/dashboard.py
import builtins
import curses
import textwrap
from typing import List

class CursesDashboard:
    def __init__(self, game: "Game"):
        self.game = game
        self.log_lines: List[str] = []
        self._orig_print = builtins.print
        self.max_log = 200

    def _print_to_log(self, *args, **kwargs):
        s = " ".join(str(a) for a in args)
        for line in s.splitlines() or [""]:
            self.log_lines.append(line)
        if len(self.log_lines) > self.max_log:
            self.log_lines = self.log_lines[-self.max_log:]

    def _draw_boxed(self, win, title, y, x, h, w, lines):
        win.attron(curses.A_BOLD)
        win.addstr(y, x, " " + title + " ")
        win.attroff(curses.A_BOLD)
        for i in range(w):
            win.addch(y+1, x+i, curses.ACS_HLINE)
            win.addch(y+h-1, x+i, curses.ACS_HLINE)
        for j in range(h):
            win.addch(y+j, x, curses.ACS_VLINE)
            win.addch(y+j, x+w-1, curses.ACS_VLINE)
        win.addch(y+1, x, curses.ACS_ULCORNER)
        win.addch(y+1, x+w-1, curses.ACS_URCORNER)
        win.addch(y+h-1, x, curses.ACS_LLCORNER)
        win.addch(y+h-1, x+w-1, curses.ACS_LRCORNER)

        inner_y = y+2
        inner_x = x+2
        inner_w = w-4
        inner_h = h-4
        for idx in range(min(inner_h, len(lines))):
            line = lines[idx]
            chunks = textwrap.wrap(line, inner_w) or [""]
            if idx + len(chunks) > inner_h:
                chunks = chunks[:max(0, inner_h - idx)]
            for c in chunks:
                if inner_y < y + h - 1:
                    win.addstr(inner_y, inner_x, c[:inner_w])
                    inner_y += 1

    def _render(self, stdscr, cmd_buffer):
        stdscr.clear()
        H, W = stdscr.getmaxyx()
        input_h = 1
        row1_h = 6
        row2_h = max(5, (H - input_h - row1_h) // 3)
        row3_h = H - input_h - row1_h - row2_h

        s = self.game.portfolio.stats(self.game.market)
        pos_summary = ", ".join(
            f"{kind}:{ticker}:{qty}"
            for ticker, (kind, qty) in self.game.portfolio.positions.items()
        ) or "none"
        stats_lines = [
            f"Day: {s['day']} | Cash: {s['cash']:.2f} | Value: {s['total_value']:.2f} | PnL: {s['pnl']:.2f} ({s['return_pct']:.2f}%)",
            f"Positions: {pos_summary}"
        ]
        snap = self.game.market.snapshot()
        price_lines = [", ".join(f"{sym}:{px:.2f}" for sym, px in snap.items())]

        self._draw_boxed(stdscr, "Stats", 0, 0, row1_h, W//2, stats_lines)
        self._draw_boxed(stdscr, "Prices", 0, W//2, row1_h, W - (W//2), price_lines)

        pos_lines = []
        if not self.game.portfolio.positions:
            pos_lines.append("(aucune)")
        else:
            for ticker, (kind, qty) in self.game.portfolio.positions.items():
                px = self.game.market.quote(kind, ticker)
                pos_lines.append(
                    f"{kind}:{ticker:<5}  qty:{qty:<6}  px:{px:>8.2f}  val:{qty*px:>10.2f}"
                )
            pos_lines.append(f"Cash: {self.game.portfolio.cash:.2f}")
        self._draw_boxed(stdscr, "Positions", row1_h, 0, row2_h, W, pos_lines)

        last_log = self.log_lines[-(row3_h-4):] if row3_h >= 4 else []
        self._draw_boxed(stdscr, "Log", row1_h + row2_h, 0, row3_h, W, last_log)

        stdscr.attron(curses.A_REVERSE)
        help_text = " BUY/SELL/NEXT/QUOTE/POS/LOG/STATS/HELP/QUIT — Tape ta commande et Enter "
        stdscr.addstr(H-1, 0, (help_text + (" " * W))[:W])
        stdscr.attroff(curses.A_REVERSE)

        prompt = f"> {cmd_buffer}"
        stdscr.addstr(H-1, 0, prompt[:W])

        stdscr.refresh()

    def _input_loop(self, stdscr):
        curses.curs_set(1)
        stdscr.nodelay(False)
        stdscr.keypad(True)
        builtins.print = self._print_to_log
        try:
            self._print_to_log("Bienvenue ! Tapez HELP pour l'aide.")
            self.game.banner()
            cmd_buffer = ""
            self._render(stdscr, cmd_buffer)
            while True:
                ch = stdscr.get_wch()
                if isinstance(ch, str) and ch == "\n":
                    line = cmd_buffer.strip()
                    if line:
                        keep_running = self.game.handle(line)
                        cmd_buffer = ""
                        if not keep_running:
                            break
                    self._render(stdscr, cmd_buffer)
                elif ch in (curses.KEY_BACKSPACE, "\b", "\x7f"):
                    cmd_buffer = cmd_buffer[:-1]
                    self._render(stdscr, cmd_buffer)
                elif isinstance(ch, str) and ch.isprintable():
                    cmd_buffer += ch
                    self._render(stdscr, cmd_buffer)
                elif ch == curses.KEY_RESIZE:
                    self._render(stdscr, cmd_buffer)
        finally:
            builtins.print = self._orig_print

    def run(self):
        curses.wrapper(self._input_loop)
