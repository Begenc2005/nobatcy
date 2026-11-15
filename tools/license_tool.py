"""Licence tool - for the vendor only. Never give this tool's key file to anyone.

    license_tool                     opens a window
    license_tool keygen              makes a new private key (once; keep it safe and backed up)
    license_tool issue --machine CODE --customer NAME --term 1y
    license_tool show LICENCE_FILE

The private key signs licences. Whoever has it can make licences, and a lost key cannot be
recovered - licences could then only be made after shipping a new engine build.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import json
import secrets
import sys
from datetime import date
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
from fr_engine import license as lic  # noqa: E402

TERMS = {"1m": 1, "6m": 6, "1y": 12, "lifetime": None}
TERM_NAMES = {"1m": "1 month", "6m": "6 months", "1y": "1 year", "lifetime": "Lifetime"}
DEFAULT_KEY = "license_private.pem"


def add_months(day: date, months: int) -> date:
    y, m = divmod(day.month - 1 + months, 12)
    y, m = day.year + y, m + 1
    return date(y, m, min(day.day, calendar.monthrange(y, m)[1]))


def load_key(path: str) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(Path(path).read_bytes(), None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("not a licence key file")
    return key


def public_hex(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def keygen(out: str) -> str:
    path = Path(out)
    if path.exists():
        raise FileExistsError(f"{path} already exists - a key is made only once")
    key = Ed25519PrivateKey.generate()
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    return public_hex(key)


def issue(key_path: str, machine: str, customer: str, term: str = "1y", expires: str = "", mode: str = "any",
          cameras: int = 0, today: date | None = None) -> tuple[str, dict]:
    """Make a licence text for one computer. Returns the text and what it says."""
    key = load_key(key_path)
    if public_hex(key) not in lic.PUBLIC_KEYS:
        raise ValueError("this key does not belong to the engine build (its public key is not in the engine)")
    if not customer.strip():
        raise ValueError("the customer name is missing")
    today = today or date.today()
    if expires:
        end = date.fromisoformat(expires).isoformat()
    else:
        months = TERMS[term]
        end = add_months(today, months).isoformat() if months else None
    if end and end < today.isoformat():
        raise ValueError("the end date lies in the past")
    payload = {"v": 1, "id": secrets.token_hex(4), "customer": customer.strip()[:120],
               "machine": lic.parse_machine_code(machine), "issued": today.isoformat(), "expires": end,
               "mode": mode if mode in ("hotel", "market") else "any", "cameras": max(0, int(cameras))}
    text = lic.encode(payload, key)
    register = Path(key_path).with_name("licenses.csv")
    new = not register.exists()
    with register.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["id", "issued", "expires", "customer", "mode", "cameras", "machine_code"])
        w.writerow([payload["id"], payload["issued"], end or "lifetime", payload["customer"], payload["mode"],
                    payload["cameras"], lic.machine_code(payload["machine"])])
    return text, payload


def describe(payload: dict) -> str:
    return (f"Licence {payload['id']} for {payload['customer']}\n"
            f"valid from {payload['issued']} until {payload.get('expires') or 'forever'}"
            f" | site type: {payload.get('mode', 'any')} | cameras: {payload.get('cameras') or 'unlimited'}\n"
            f"computer: {lic.machine_code(payload['machine'])}")


def window(check_only: bool = False) -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("Face Recognition - licence tool")
    root.minsize(640, 520)
    frm = ttk.Frame(root, padding=16)
    frm.pack(fill="both", expand=True)
    frm.columnconfigure(1, weight=1)
    key = tk.StringVar(value=DEFAULT_KEY if Path(DEFAULT_KEY).exists() else "")
    machine, customer, cams, until = tk.StringVar(), tk.StringVar(), tk.StringVar(value="0"), tk.StringVar()
    term, mode = tk.StringVar(value=TERM_NAMES["1y"]), tk.StringVar(value="any")

    def row(r: int, label: str, widget) -> None:
        ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", pady=5, padx=(0, 12))
        widget.grid(row=r, column=1, sticky="ew", pady=5)

    keyrow = ttk.Frame(frm)
    keyrow.columnconfigure(0, weight=1)
    ttk.Entry(keyrow, textvariable=key).grid(row=0, column=0, sticky="ew")
    ttk.Button(keyrow, text="Browse...", command=lambda: key.set(
        filedialog.askopenfilename(title="Private key file", filetypes=[("Key file", "*.pem"), ("All files", "*.*")]) or key.get())
               ).grid(row=0, column=1, padx=(8, 0))
    row(0, "Private key file", keyrow)
    row(1, "Machine code (from the customer)", ttk.Entry(frm, textvariable=machine, font=("Consolas", 11)))
    row(2, "Customer", ttk.Entry(frm, textvariable=customer))
    row(3, "Term", ttk.Combobox(frm, textvariable=term, values=list(TERM_NAMES.values()), state="readonly"))
    row(4, "...or end date (YYYY-MM-DD)", ttk.Entry(frm, textvariable=until))
    row(5, "Site type", ttk.Combobox(frm, textvariable=mode, values=["any", "hotel", "market"], state="readonly"))
    row(6, "Cameras (0 = unlimited)", ttk.Entry(frm, textvariable=cams))
    out = tk.Text(frm, height=9, wrap="char", font=("Consolas", 10))
    out.grid(row=8, column=0, columnspan=2, sticky="nsew", pady=(10, 6))
    frm.rowconfigure(8, weight=1)
    info = ttk.Label(frm, text="", justify="left")
    info.grid(row=9, column=0, columnspan=2, sticky="w")
    made = {"text": "", "payload": None}

    def make() -> None:
        try:
            code = {v: k for k, v in TERM_NAMES.items()}[term.get()]
            text, payload = issue(key.get().strip(), machine.get(), customer.get(), code, until.get().strip(), mode.get(),
                                  int(cams.get() or 0))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Licence not made", str(exc) or exc.__class__.__name__)
            return
        made.update(text=text, payload=payload)
        out.delete("1.0", "end")
        out.insert("1.0", text)
        info.config(text=describe(payload))

    def save() -> None:
        if not made["text"]:
            return
        name = "".join(c if c.isalnum() else "_" for c in made["payload"]["customer"])[:40] or "licence"
        path = filedialog.asksaveasfilename(title="Save the licence", defaultextension=".frlic", initialfile=f"{name}.frlic",
                                            filetypes=[("Licence", "*.frlic")])
        if path:
            Path(path).write_text(made["text"])

    def copy() -> None:
        if made["text"]:
            root.clipboard_clear()
            root.clipboard_append(made["text"])

    buttons = ttk.Frame(frm)
    buttons.grid(row=7, column=0, columnspan=2, sticky="e", pady=(8, 0))
    ttk.Button(buttons, text="Make licence", command=make).pack(side="left")
    ttk.Button(buttons, text="Copy", command=copy).pack(side="left", padx=8)
    ttk.Button(buttons, text="Save as file...", command=save).pack(side="left")
    if check_only:
        root.after(300, root.destroy)  # build the window once to prove it can be built, then leave
    root.mainloop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="license_tool", description="Make licences for the Face Recognition engine.")
    sub = ap.add_subparsers(dest="cmd")
    k = sub.add_parser("keygen", help="make a new private key")
    k.add_argument("--out", default=DEFAULT_KEY)
    i = sub.add_parser("issue", help="make a licence for one computer")
    i.add_argument("--key", default=DEFAULT_KEY)
    i.add_argument("--machine", required=True, help="the machine code shown by the customer's program")
    i.add_argument("--customer", required=True)
    i.add_argument("--term", choices=list(TERMS), default="1y")
    i.add_argument("--expires", default="", help="end date YYYY-MM-DD instead of a term")
    i.add_argument("--mode", choices=["any", "hotel", "market"], default="any")
    i.add_argument("--cameras", type=int, default=0, help="most cameras that may run (0 = unlimited)")
    i.add_argument("--out", help="write the licence to this file")
    s = sub.add_parser("show", help="show what a licence says")
    s.add_argument("license")
    sub.add_parser("selfcheck", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.cmd in (None, "selfcheck"):
        window(check_only=args.cmd == "selfcheck")
        return 0
    try:
        if args.cmd == "keygen":
            print("Private key written to", args.out)
            print("Public key (goes into engine/fr_engine/license.py, PUBLIC_KEYS):", keygen(args.out))
        elif args.cmd == "issue":
            text, payload = issue(args.key, args.machine, args.customer, args.term, args.expires, args.mode, args.cameras)
            if args.out:
                Path(args.out).write_text(text)
            print(describe(payload))
            print(text)
        else:
            src = Path(args.license).read_text() if Path(args.license).exists() else args.license
            print(json.dumps(lic.decode(src), indent=2, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        print("Error:", exc if str(exc) else exc.__class__.__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
