import tkinter as tk
from tkinter import ttk

# --- Tutorial Overlay ---
class TutorialOverlay:
    def __init__(self, root, steps, on_close=None):
        self.root = root
        self.steps = steps
        self.on_close = on_close
        self.step_idx = 0
        self._overlay = None
        self._box = None
        self._title_var = tk.StringVar()
        self._text_var  = tk.StringVar()


    def start(self):
        if not self.steps:
            # rien à montrer : fermer proprement
            self._safe_finish()
            return

        self._overlay = tk.Toplevel(self.root)

        # 1) D’abord on cache, pour pouvoir changer des attributs sans clignoter
        self._overlay.withdraw()

        # 2) Lier au parent (meilleure modalité)
        try:
            self._overlay.transient(self.root)
        except Exception:
            pass

        # 3) Rendre borderless (mais ATTENTION: certains WM n’aiment pas; on garde un fallback plus bas)
        self._overlay.overrideredirect(True)

        # 4) Options visuelles
        try:
            self._overlay.attributes("-topmost", True)
        except Exception:
            pass
        try:
            self._overlay.attributes("-alpha", 0.75)
        except Exception:
            pass
        self._overlay.configure(bg="#000000")

        # 5) Dimensionner/positionner à la taille de la fenêtre racine
        self._position_overlay_to_root()

        # 6) Montrer + placer devant + focus
        self._overlay.deiconify()
        self._overlay.lift()
        try:
            self._overlay.focus_force()
        except Exception:
            pass

        # 7) Prendre le grab (après affichage et focus)
        try:
            self._overlay.grab_set()
        except Exception:
            pass

        # 8) Fallback de sécurité: si malgré tout la fenêtre n’est pas “viewable”,
        #    on désactive overrideredirect et on re-lève la fenêtre.
        def _ensure_visible():
            try:
                if not self._overlay.winfo_viewable():
                    # enlever borderless, remontrer, replacer, puis éventuellement remettre borderless
                    self._overlay.overrideredirect(False)
                    self._overlay.deiconify()
                    self._overlay.lift()
                    try:
                        self._overlay.focus_force()
                    except Exception:
                        pass
                    # si tu veux absolument borderless, tu peux tenter de le remettre ici :
                    # self._overlay.overrideredirect(True)
            except Exception:
                pass

        self._overlay.after(150, _ensure_visible)  # petit heartbeat


        # fermer au clavier
        self._overlay.bind("<Escape>", lambda _e: self.stop())

        self._box = ttk.Frame(self._overlay, padding=16)
        self._box.place(relx=0.5, rely=0.5, anchor="center")
        ttk.Label(self._box, textvariable=self._title_var, font=("Segoe UI", 14, "bold")).pack(pady=(0, 8))
        ttk.Label(self._box, textvariable=self._text_var, wraplength=520, justify="center").pack(pady=(0, 12))

        btns = ttk.Frame(self._box); btns.pack()
        ttk.Button(btns, text="Suivant", command=self.next).pack(side="left", padx=6)

        self._apply_step()
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self._overlay.bind("<Configure>", self._on_root_configure, add="+")

    def _position_overlay_to_root(self):
        self.root.update_idletasks()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        if w <= 1 or h <= 1:
            w, h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self._overlay.geometry(f"{w}x{h}+{x}+{y}")

    def _on_root_configure(self, _=None):
        if self._overlay and self._overlay.winfo_exists():
            self._position_overlay_to_root()

    def _apply_step(self):
        s = self.steps[self.step_idx]
        self._title_var.set(s.get("title", "Tutoriel"))
        self._text_var.set(s.get("text", ""))

    def next(self):
        if self.step_idx + 1 < len(self.steps):
            self.step_idx += 1
            self._apply_step()
        else:
            self.stop()

    def skip(self):
        self.stop()

    def stop(self):
        # relâche et détruit, puis notifie le parent
        try:
            if self._overlay and self._overlay.winfo_exists():
                try:
                    self._overlay.grab_release()
                except Exception:
                    pass
                self._overlay.destroy()
        except Exception:
            pass
        self._overlay = None
        self._safe_finish()

    def _safe_finish(self):
        # callback de fin (réactive l’UI côté GUI)
        try:
            if callable(self.on_close):
                self.on_close()
        except Exception:
            pass
    
    def _safe_destroy(self):
        try:
            if self._overlay and self._overlay.winfo_exists():
                self._overlay.grab_release()
                self._overlay.destroy()
        except Exception:
            pass
        
    

