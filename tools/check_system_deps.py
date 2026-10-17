"""Verify system dependencies: python packages, headless chromium, tesseract, libmagic."""
import importlib
import shutil
import subprocess
import sys

PACKAGES = ["playwright", "flask", "requests", "dotenv", "bs4", "pytest", "yaml", "rapidfuzz"]


def check_packages():
    bad = []
    for name in PACKAGES:
        try:
            importlib.import_module(name)
        except Exception as exc:
            bad.append(f"{name}: {exc}")
    return bad


def check_chromium():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto("about:blank")
            browser.close()
        return None
    except Exception as exc:
        return str(exc).splitlines()[0]


def check_tesseract():
    exe = shutil.which("tesseract")
    if not exe:
        return "tesseract not found (apt: tesseract-ocr)"
    out = subprocess.run([exe, "--version"], capture_output=True, text=True)
    return None if out.returncode == 0 else "tesseract --version failed"


def check_libmagic():
    try:
        import ctypes.util
        return None if ctypes.util.find_library("magic") else "libmagic not found (apt: libmagic1)"
    except Exception as exc:
        return str(exc)


def main():
    problems = [f"package {p}" for p in check_packages()]
    for label, fn in (("chromium", check_chromium), ("tesseract", check_tesseract), ("libmagic", check_libmagic)):
        err = fn()
        print(f"{label}: {'OK' if err is None else 'MISSING - ' + err}")
        if err:
            problems.append(f"{label}: {err}")
    print("packages:", "OK" if not check_packages() else "MISSING")
    if problems:
        print("PROBLEMS:", *problems, sep="\n  ")
        return 1
    print("all system dependencies OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
