# The floating reactor on Linux: a small always-on-top tile with the same glowing reactor as on Windows
# (drawn by floating.Painter), its colour following what Mind is doing.
#   click        = a small text box to type to Mind (click again, or Esc, closes it; while Mind talks: stop)
#   double-click = the HUD
#   drag         = move it anywhere (it remembers the place)
# Mind's reply shows in a small bubble beside it and fades away a few seconds after Mind goes quiet.
# Built with Tk (comes with Python). Linux desktops don't give Tk see-through windows, so the reactor sits
# on a small dark tile instead of floating free.
import math
import queue
import threading
import time

import state

TILE = 84            # the tile's size in pixels
BACK = "#070c12"     # the tile's colour
EDGE = "#12303c"
BUBBLE_WIDTH = 300
SHOW_SECONDS = 5     # the bubble stays this long after Mind goes quiet
DOUBLE = 0.35        # two clicks this close = a double-click

thread = None
asks = queue.Queue()  # ("hide" | "box" | "close_box", None) from other threads
shown = {"on": False, "box": False}


def is_shown():
    return thread is not None and thread.is_alive() and shown["on"]


def show():
    global thread
    if thread is not None and thread.is_alive():
        return
    thread = threading.Thread(target=run_safely, daemon=True)
    thread.start()


def hide():
    if thread is not None and thread.is_alive():
        asks.put(("hide", None))
        thread.join(3)


def open_box():
    # The text box beside the reactor (asked from other threads too)
    asks.put(("close_box" if shown["box"] else "box", None))
    return not shown["box"]


def run_safely():
    try:
        run()
    except Exception as problem:
        print(f"(The floating reactor stopped: {str(problem)[:120]})")
    finally:
        shown.update(on=False, box=False)


def run():
    import tkinter as tk
    from PIL import Image, ImageDraw, ImageTk
    import floating
    from memory import profile, save_profile

    root = tk.Tk()
    root.overrideredirect(True)  # no title bar, no border
    root.attributes("-topmost", True)
    root.configure(bg=BACK)
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    x, y = profile.get("floating_linux_spot") or (screen_w - TILE - 24, screen_h - TILE - 90)
    x, y = max(0, min(screen_w - TILE, int(x))), max(0, min(screen_h - TILE, int(y)))
    root.geometry(f"{TILE}x{TILE}+{x}+{y}")
    picture = tk.Label(root, bg=BACK, bd=0, highlightthickness=0, cursor="hand2")
    picture.pack(fill="both", expand=True)
    shown["on"] = True

    painter = floating.Painter(scale=1.0, size=1.0)
    tile = Image.new("RGBA", (TILE, TILE), BACK)
    ImageDraw.Draw(tile).rounded_rectangle([0, 0, TILE - 1, TILE - 1], radius=16, outline=EDGE, width=1)
    keep = {}  # (Tk forgets a picture nobody holds on to)

    # ---------- the reply bubble ----------
    bubble = tk.Toplevel(root)
    bubble.overrideredirect(True)
    bubble.attributes("-topmost", True)
    bubble.configure(bg=EDGE)
    words = tk.Label(bubble, bg=BACK, fg="#d6f4ff", font=("Sans", 10), wraplength=BUBBLE_WIDTH - 24, justify="left",
                     padx=12, pady=9)
    words.pack(padx=1, pady=1)
    bubble.withdraw()
    talk = {"key": None, "hide_at": 0.0, "closed": None, "up": False}

    def place_beside(window, width, height):
        # Left of the reactor when it's on the right half of the screen, else right of it; never off screen
        rx, ry = root.winfo_x(), root.winfo_y()
        left = rx - width - 10 if rx + TILE / 2 > screen_w / 2 else rx + TILE + 10
        top = max(4, min(screen_h - height - 4, ry + TILE // 2 - height // 2))
        window.geometry(f"+{int(max(4, min(screen_w - width - 4, left)))}+{int(top)}")

    def show_bubble(text):
        words.configure(text=text if len(text) < 600 else text[:600].rsplit(" ", 1)[0] + "...")
        bubble.update_idletasks()
        place_beside(bubble, bubble.winfo_reqwidth(), bubble.winfo_reqheight())
        bubble.deiconify()
        bubble.lift()
        talk["up"] = True

    def hide_bubble():
        bubble.withdraw()
        talk["up"] = False

    def close_bubble(event=None):
        talk["closed"] = talk["key"]
        hide_bubble()
    words.bind("<Button-1>", close_bubble)

    # ---------- the text box ----------
    box = tk.Toplevel(root)
    box.overrideredirect(True)
    box.attributes("-topmost", True)
    box.configure(bg=EDGE)
    entry = tk.Entry(box, bg=BACK, fg="#eafaff", insertbackground="#28c8ff", relief="flat", font=("Sans", 11), width=34)
    entry.pack(padx=1, pady=1, ipady=7, ipadx=8)
    box.withdraw()
    hint = "Type to Mind…  (try: help)"

    def open_text_box():
        hide_bubble()
        box.update_idletasks()
        place_beside(box, box.winfo_reqwidth(), box.winfo_reqheight())
        box.deiconify()
        box.lift()
        entry.delete(0, "end")
        entry.insert(0, hint)
        entry.configure(fg="#5c7f8c")
        entry.icursor(0)
        shown["box"] = True
        take_keyboard(0)

    def take_keyboard(tries):
        # A window with no title bar isn't handed the keyboard by the desktop: it's asked for directly, once
        # the box is really on screen (asking right away went nowhere: the typing landed in the other app)
        if not shown["box"]:
            return
        box.lift()
        try:
            entry.focus_force()
            import everywhere
            if everywhere.DESK:
                everywhere.DESK.run("xdotool", "windowfocus", str(box.winfo_id()))
                entry.focus_force()
        except Exception:
            pass
        if tries < 4 and root.focus_get() is not entry:
            root.after(90, lambda: take_keyboard(tries + 1))

    def close_text_box(event=None):
        box.withdraw()
        shown["box"] = False

    def on_key(event):
        if entry.get() == hint or entry.cget("fg") == "#5c7f8c":
            entry.delete(0, "end")  # the first key replaces the hint
            entry.configure(fg="#eafaff")
        try:
            import typebox
            typebox.get_brain_ready()  # (the brain connection opens while you type: a faster answer)
        except Exception:
            pass

    def send(event=None):
        text = entry.get().strip()
        close_text_box()
        if text and text != hint:
            state.type_command(text)
    entry.bind("<Key>", on_key)
    entry.bind("<Return>", send)
    entry.bind("<Escape>", close_text_box)
    entry.bind("<Control-BackSpace>", lambda e: (entry.delete(0, "end"), "break")[1])

    # ---------- the mouse on the reactor ----------
    mouse = {"down": None, "moved": False, "last_click": 0.0, "single": None}

    def on_down(event):
        mouse.update(down=(event.x_root, event.y_root, root.winfo_x(), root.winfo_y()), moved=False)

    def on_move(event):
        if not mouse["down"]:
            return
        x0, y0, wx, wy = mouse["down"]
        dx, dy = event.x_root - x0, event.y_root - y0
        if mouse["moved"] or abs(dx) > 4 or abs(dy) > 4:
            mouse["moved"] = True
            root.geometry(f"+{max(0, min(screen_w - TILE, wx + dx))}+{max(0, min(screen_h - TILE, wy + dy))}")
            if talk["up"]:
                hide_bubble()
            if shown["box"]:
                close_text_box()

    def single():
        mouse["single"] = None
        if shown["box"]:
            return close_text_box()
        if state.status in ("speaking", "thinking"):
            def stop():
                import live_brain
                if not live_brain.stop_talk():
                    state.click()
            threading.Thread(target=stop, daemon=True).start()
            return
        open_text_box()

    def on_up(event):
        was_drag = mouse["moved"]
        mouse["down"] = None
        if was_drag:
            profile["floating_linux_spot"] = [root.winfo_x(), root.winfo_y()]
            save_profile()
            return
        now = time.time()
        if now - mouse["last_click"] < DOUBLE:  # the second click of a double-click: the HUD
            if mouse["single"]:
                root.after_cancel(mouse["single"])
                mouse["single"] = None
            close_text_box()
            import hud
            threading.Thread(target=hud.open_hud, daemon=True).start()
            mouse["last_click"] = 0.0
            return
        mouse["last_click"] = now
        mouse["single"] = root.after(int(DOUBLE * 1000), single)
    picture.bind("<Button-1>", on_down)
    picture.bind("<B1-Motion>", on_move)
    picture.bind("<ButtonRelease-1>", on_up)

    # ---------- drawing ----------
    def tick():
        try:
            while True:
                ask, _ = asks.get_nowait()
                if ask == "hide":
                    root.destroy()
                    return
                if ask == "box":
                    open_text_box()
                if ask == "close_box":
                    close_text_box()
        except queue.Empty:
            pass
        now = time.time()
        status = "muted" if state.muted or state.status == "call" else state.status
        color, bright, speed = floating.LOOKS.get(status, floating.LOOKS["waiting"])
        if color is floating.BLUE:
            color = floating.theme_color()
        painter.color = floating.mix(painter.color, color, 0.35)
        painter.bright += (bright - painter.bright) * 0.35
        busy = status in ("listening", "thinking", "speaking")
        painter.angle = (painter.angle + speed * (0.07 if busy else 0.16)) % 360
        if status == "listening":
            pulse = min(1, state.level * 2.5)
        elif status == "speaking":
            pulse = 0.55 + 0.3 * math.sin(now * 9) + 0.15 * math.sin(now * 23)
        elif status == "thinking":
            pulse = 0.45 + 0.2 * math.sin(now * 5)
        else:
            pulse = 0.25 + 0.12 * math.sin(now * 1.6)
        frame = tile.copy()
        reactor = painter.reactor(now, pulse)
        frame.alpha_composite(reactor, ((TILE - reactor.width) // 2, (TILE - reactor.height) // 2))
        keep["picture"] = ImageTk.PhotoImage(frame)
        picture.configure(image=keep["picture"])

        # Mind's newest reply, beside the reactor
        reply = next((m for m in reversed(state.messages) if m["who"] == "mind"), None)
        if reply and not shown["box"]:
            key = (reply["id"], len(reply["text"]))
            if key != talk["key"] and talk["closed"] != key and (talk["key"] is not None or busy):
                show_bubble(reply["text"])
                talk["hide_at"] = now + SHOW_SECONDS + min(20, len(reply["text"]) / 25)
            if talk["key"] is None or key != talk["key"]:
                talk["key"] = key
            if busy and talk["up"]:
                talk["hide_at"] = max(talk["hide_at"], now + SHOW_SECONDS)
        if talk["up"] and now > talk["hide_at"]:
            hide_bubble()
        root.after(70 if busy else 160, tick)

    root.after(50, tick)
    root.mainloop()
