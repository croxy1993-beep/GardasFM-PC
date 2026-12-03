"""Gardaş FM kurulum ve başlatıcı (EXE).
İlk çalıştırmada eksik her şeyi (Python, VLC, paketler, uygulama) kullanıcı klasörüne kurar, sonra uygulamayı açar.
Kuruluysa pencere göstermeden doğrudan uygulamayı açar. Yönetici izni gerekmez."""
import ctypes
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(os.environ.get("GARDAS_BASE") or (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "GardasFM"))
PY_DIR, VLC_DIR = BASE / "python", BASE / "vlc"
APP_PY, LOG, MARK = BASE / "gardas_fm.py", BASE / "kurulum.log", BASE / "hazir.json"
RAW = "https://raw.githubusercontent.com/croxy1993-beep/GardasFM-PC/main/gardas_fm.py"
PY_VER = "3.12.8"
PY_URLS = [f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-amd64.exe",
           f"https://registry.npmmirror.com/-/binary/python/{PY_VER}/python-{PY_VER}-amd64.exe",
           f"https://mirrors.huaweicloud.com/python/{PY_VER}/python-{PY_VER}-amd64.exe"]
NUGET_URL = f"https://www.nuget.org/api/v2/package/python/{PY_VER}"
VLC_URLS = ["https://get.videolan.org/vlc/3.0.21/win64/vlc-3.0.21-win64.zip",
            "https://download.videolan.org/pub/videolan/vlc/3.0.21/win64/vlc-3.0.21-win64.zip"]
PACKAGES = ["customtkinter", "python-vlc", "yt-dlp[default]", "requests", "Pillow", "pystray", "pypresence", "pywebview"]
IMPORT_TEST = "import customtkinter, vlc, yt_dlp, requests, PIL, pystray, pypresence"
NOWIN = 0x08000000                                   # CREATE_NO_WINDOW
DETACH = 0x00000008 | 0x00000200                     # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
STEPS = ["Python", "Ses motoru (VLC)", "Paketler", "Gardaş FM"]

ACTIVE_PY = PY_DIR / "python.exe"
ACTIVE_PYW = PY_DIR / "pythonw.exe"


def log(msg):
    try:
        BASE.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def download(url, dest, cb=None, limit=1200):
    """url -> dest. Veri 30 sn hiç gelmezse hata verir (takılmayı önler); cb(inen, toplam, bayt/sn)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "GardasFM-kurulum"})
    t0 = time.time()
    got = 0
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            chunk = r.read(128 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            now = time.time()
            if now - t0 > limit:
                raise TimeoutError("indirme çok uzun sürdü")
            if cb:
                cb(got, total, got / max(now - t0, 0.2))
    return dest


def download_any(urls, dest, cb=None):
    last = None
    for u in urls:
        try:
            log("indiriliyor: " + u)
            return download(u, dest, cb)
        except Exception as ex:
            last = ex
            log(f"indirme olmadı ({u}): {ex}")
    raise last or RuntimeError("indirme olmadı")


def run(cmd, timeout=None, **kw):
    log("çalıştır: " + " ".join(map(str, cmd)))
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NOWIN if os.name == "nt" else 0, **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, b"", b"zaman asimi")


def _probe_python(cmd_prefix):
    res = run([*cmd_prefix, "-c", "import sys, tkinter, ssl, sqlite3; print(sys.executable)"], timeout=60)
    if res.returncode != 0:
        return None
    exe_str = res.stdout.decode("utf-8", errors="replace").strip().splitlines()
    if not exe_str:
        return None
    py_exe = Path(exe_str[-1].strip())
    if not py_exe.exists():
        return None
    pyw_exe = py_exe.with_name("pythonw.exe")
    return py_exe, (pyw_exe if pyw_exe.exists() else py_exe)


def find_existing_python():
    candidates = [
        [str(PY_DIR / "python.exe")],
        ["python3.15"],
        ["python3.12"],
        ["python3"],
        ["python"],
        ["py", "-3.15"],
        ["py", "-3.12"],
        ["py"],
    ]
    for prefix in candidates:
        if prefix[0].endswith(".exe") and not Path(prefix[0]).exists():
            continue
        if shutil.which(prefix[0]) is None and not Path(prefix[0]).exists():
            continue
        found = _probe_python(prefix)
        if found:
            return found
    return None


def py_ok(py_exe=None):
    exe = Path(py_exe) if py_exe else ACTIVE_PY
    pyw = exe.with_name("pythonw.exe")
    return exe.exists() and pyw.exists() and run([str(exe), "-c", "import tkinter, ssl, sqlite3"], timeout=90).returncode == 0


def python_nuget(ui):
    """Hızlı yol: kurucu çalıştırmadan, NuGet'teki Python paketini açar (birkaç saniye, izin penceresi yok)."""
    ui.detail("Python indiriliyor (hızlı yol)...")
    z = download_any([NUGET_URL], BASE / "python.nupkg", ui.dl)
    tmp = BASE / "py_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    ui.detail("Python açılıyor...")
    ui.prog(-1)
    with zipfile.ZipFile(z) as zf:
        for m in zf.namelist():
            if m.startswith("tools/") and not m.endswith("/"):
                zf.extract(m, tmp)
    inner = tmp / "tools"
    if not (inner / "python.exe").exists():
        raise RuntimeError("Python paketi beklenen biçimde değil")
    shutil.rmtree(PY_DIR, ignore_errors=True)
    shutil.move(str(inner), str(PY_DIR))
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        z.unlink()
    except Exception:
        pass
    ui.detail("pip hazırlanıyor...")
    run([str(PY_DIR / "python.exe"), "-m", "ensurepip", "--upgrade"], timeout=300)
    if not py_ok(PY_DIR / "python.exe"):
        raise RuntimeError("hızlı Python tkinter içermiyor")


def python_installer(ui):
    """Yedek yol: python.org kurucusu (/passive: kendi penceresini gösterir, takılırsa 10 dk sonra durdurulur)."""
    run(["taskkill", "/F", "/IM", "py_kurulum.exe"], timeout=30)          # önceki takılmış kurucu varsa kapat
    shutil.rmtree(PY_DIR, ignore_errors=True)
    setup = download_any(PY_URLS, BASE / "py_kurulum.exe", ui.dl)
    py_log = BASE / "python_kurulum.log"
    ui.prog(-1)
    p = subprocess.Popen([str(setup), "/passive", "InstallAllUsers=0", "PrependPath=0", "Include_launcher=0", "Include_test=0",
                          "Include_doc=0", "Include_tcltk=1", "Include_pip=1", f"TargetDir={PY_DIR}",
                          "/log", str(py_log)])
    t0 = time.time()
    while p.poll() is None:
        time.sleep(1)
        el = int(time.time() - t0)
        ui.detail(f"Python kuruluyor... {el // 60}:{el % 60:02d}  (genelde 1-3 dk; bir pencere çıkarsa onay ver)")
        if el > 600:
            p.kill()
            raise TimeoutError("Python kurulumu 10 dakikayı geçti. Görev Yöneticisi'nden py_kurulum.exe'yi kapatıp tekrar dene.")
    try:
        setup.unlink()
    except Exception:
        pass
    if not py_ok(PY_DIR / "python.exe"):
        tail = ""
        try:
            lines = py_log.read_text(encoding="utf-16", errors="ignore").splitlines()
            tail = " | " + " / ".join(lines[-3:]) if lines else ""
        except Exception:
            pass
        raise RuntimeError(f"Python kurulamadı (kod={p.returncode}){tail}")


def ensure_python(ui):
    global ACTIVE_PY, ACTIVE_PYW
    existing = find_existing_python()
    if existing:
        ACTIVE_PY, ACTIVE_PYW = existing
        log(f"mevcut python kullanılıyor: {ACTIVE_PY}")
        ui.detail(f"Mevcut Python bulundu: {ACTIVE_PY}")
        return
    try:
        python_nuget(ui)
        ACTIVE_PY = PY_DIR / "python.exe"
        ACTIVE_PYW = PY_DIR / "pythonw.exe"
        return
    except Exception as ex:
        log("hızlı yol olmadı: " + repr(ex))
    ui.detail("Hızlı yol olmadı, Python kurucusu deneniyor...")
    python_installer(ui)
    ACTIVE_PY = PY_DIR / "python.exe"
    ACTIVE_PYW = PY_DIR / "pythonw.exe"


def ensure_vlc(ui):
    if (VLC_DIR / "libvlc.dll").exists():
        return
    ui.detail("VLC (ses motoru) indiriliyor...")
    z = download_any(VLC_URLS, BASE / "vlc.zip", ui.dl)
    ui.detail("VLC açılıyor...")
    ui.prog(-1)
    tmp = BASE / "vlc_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(tmp)
    inner = next((p for p in tmp.iterdir() if p.is_dir()), tmp)
    shutil.rmtree(VLC_DIR, ignore_errors=True)
    shutil.move(str(inner), str(VLC_DIR))
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        z.unlink()
    except Exception:
        pass
    if not (VLC_DIR / "libvlc.dll").exists():
        raise RuntimeError("VLC kurulamadı.")


def py_env():
    # PyInstaller'ın geçici Tcl/Tk yolları uygulamaya geçmesin (güncelleme sonrası yeniden başlatmada hata verir)
    bad = ("TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH", "PYTHONHOME", "PYTHONPATH", "_MEIPASS2")
    env = {k: v for k, v in os.environ.items() if k not in bad and not k.startswith("_PYI")}
    env["GARDAS_LAUNCHER"] = str(BASE / "GardasFM.exe")
    if (VLC_DIR / "libvlc.dll").exists():
        env["PYTHON_VLC_LIB_PATH"] = str(VLC_DIR / "libvlc.dll")
        env["PYTHON_VLC_MODULE_PATH"] = str(VLC_DIR / "plugins")
    return env


def ensure_packages(ui):
    py = str(ACTIVE_PY)
    if run([py, "-c", IMPORT_TEST], timeout=120, env=py_env()).returncode == 0:
        return
    ui.detail("Gerekli paketler kuruluyor...")
    ui.prog(5)
    p = subprocess.Popen([py, "-m", "pip", "install", "--disable-pip-version-check", "--progress-bar", "off", "-U", *PACKAGES],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         creationflags=NOWIN if os.name == "nt" else 0)
    n = 0
    for line in p.stdout:
        line = line.rstrip()
        log("pip: " + line)
        if line.startswith("Collecting "):
            n += 1
            ui.detail("Paket: " + line.split()[1][:44])
            ui.prog(min(90, 5 + n * 3))
        elif line.startswith("Installing collected"):
            ui.detail("Paketler yerleştiriliyor...")
            ui.prog(92)
    p.wait()
    if run([py, "-c", IMPORT_TEST], timeout=120, env=py_env()).returncode != 0:
        raise RuntimeError("Paketler kurulamadı. İnternet bağlantını kontrol edip tekrar dene.")


def ensure_app(ui):
    if APP_PY.exists():
        return
    ui.detail("Gardaş FM indiriliyor...")
    download(RAW, APP_PY, ui.dl)
    if not APP_PY.exists() or APP_PY.stat().st_size < 50000:
        raise RuntimeError("Uygulama dosyası indirilemedi.")


def make_shortcut():
    exe = BASE / "GardasFM.exe"
    if os.name != "nt" or not exe.exists():
        return
    ps = BASE / "kisayol.ps1"
    ps.write_text("$d=[Environment]::GetFolderPath('Desktop')\n$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Gardaş FM.lnk'))\n"
                  f"$s.TargetPath='{exe}'\n$s.WorkingDirectory='{BASE}'\n$s.IconLocation='{exe},0'\n$s.Description='Gardaş FM'\n$s.Save()\n",
                  encoding="utf-8-sig")
    run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps)], timeout=60)
    try:
        ps.unlink()
    except Exception:
        pass


def install_all(ui):
    BASE.mkdir(parents=True, exist_ok=True)
    me = Path(sys.executable)
    if getattr(sys, "frozen", False) and me.resolve() != (BASE / "GardasFM.exe").resolve():
        shutil.copy2(me, BASE / "GardasFM.exe")          # kısayol indirilenler klasörüne bağlı kalmasın
    for i, fn in enumerate((ensure_python, ensure_vlc, ensure_packages, ensure_app)):
        ui.step(i, "aktif")
        try:
            fn(ui)
        except Exception:
            ui.step(i, "hata")
            raise
        ui.step(i, "bitti")
    make_shortcut()
    MARK.write_text(json.dumps({"t": time.time(), "python": str(ACTIVE_PY), "pythonw": str(ACTIVE_PYW)}), encoding="utf-8")


def _load_saved_python():
    global ACTIVE_PY, ACTIVE_PYW
    if MARK.exists():
        try:
            data = json.loads(MARK.read_text(encoding="utf-8"))
            p_exe = Path(data.get("python", ""))
            pw_exe = Path(data.get("pythonw", ""))
            if p_exe.exists() and pw_exe.exists():
                ACTIVE_PY, ACTIVE_PYW = p_exe, pw_exe
                return
        except Exception:
            pass
    existing = find_existing_python()
    if existing:
        ACTIVE_PY, ACTIVE_PYW = existing


def is_ready():
    _load_saved_python()
    return MARK.exists() and ACTIVE_PYW.exists() and (VLC_DIR / "libvlc.dll").exists() and APP_PY.exists()


def launch():
    p = subprocess.Popen([str(ACTIVE_PYW), str(APP_PY)], cwd=str(BASE), env=py_env(),
                         creationflags=DETACH if os.name == "nt" else 0)
    log(f"uygulama başlatıldı ({ACTIVE_PYW})")
    return p


def start_app_checked():
    """Uygulamayı açar; 4 saniye içinde hemen kapanırsa (bozuk kurulum) False döner."""
    p = launch()
    for _ in range(8):
        time.sleep(0.5)
        if p.poll() is not None:
            log(f"uygulama erken kapandı, kod {p.returncode}")
            return False
    return True


# ------------------------------------------------------------------ arayüz
class SimpleUi:
    """Yedek, sade pencere (animasyonlu arayüz kurulamazsa)."""
    def __init__(self, root, tk):
        self.root, self.text = root, "Hazırlanıyor..."
        self.lab = tk.Label(root, text=self.text, fg="#f3f0ff", bg="#0e0b22", font=("Segoe UI", 11), wraplength=420)
        self.lab.pack(pady=40)
        self.root.after(300, self._tick)

    def _tick(self):
        self.lab.config(text=self.text)
        self.root.after(300, self._tick)

    def step(self, i, state):
        if state == "aktif":
            self.text = STEPS[i] + " hazırlanıyor..."

    def detail(self, t):
        self.text = t

    def prog(self, p):
        pass

    def dl(self, got, total, speed):
        if total:
            self.text = f"İndiriliyor: %{got * 100 // total}"

    def fail(self, msg, retry, close):
        self.text = "Hata: " + msg


class InstallUi:
    """Animasyonlu kurulum ekranı: parlayan halka, adım listesi, ilerleme çubuğu, geçen süre."""
    W, H = 520, 470

    def __init__(self, root, tk, logo):
        self.root, self.tk = root, tk
        self.t0 = time.time()
        self.states = ["bekliyor"] * len(STEPS)
        self.pct = -1.0
        self.detail_text = "Hazırlanıyor..."
        self.err = None
        self.cv = tk.Canvas(root, width=self.W, height=self.H, bg="#0a0720", highlightthickness=0)
        self.cv.pack()
        self.img = None
        try:
            im = tk.PhotoImage(file=str(logo))
            k = max(1, im.width() // 96)
            self.img = im.subsample(k, k)
        except Exception:
            pass
        self.btns = []
        self.tick()

    # --- işçi parçacığından çağrılır (yalnızca değer atar)
    def step(self, i, state):
        self.states[i] = state
        if state == "aktif":
            self.pct = -1.0

    def detail(self, t):
        self.detail_text = t

    def prog(self, p):
        self.pct = float(p)

    def dl(self, got, total, speed):
        mb = got / 1048576.0
        if total:
            self.pct = got * 100.0 / total
            self.detail_text = f"İndiriliyor: {mb:.1f} / {total / 1048576.0:.1f} MB  ·  {speed / 1048576.0:.1f} MB/sn"
        else:
            self.detail_text = f"İndiriliyor: {mb:.1f} MB"

    def fail(self, msg, retry, close):
        self.err = msg
        self.btns = [("Tekrar dene", retry), ("Kayıt dosyasını aç", lambda: os.startfile(str(LOG)) if os.name == "nt" else None), ("Kapat", close)]
        x = 90
        for text, cmd in self.btns:
            b = self.tk.Button(self.root, text=text, command=cmd, bg="#241a52", fg="white", relief="flat", padx=10, pady=4)
            self.cv.create_window(x + 60, 440, window=b, tags="btn")
            x += 150

    # --- çizim (Tk iş parçacığı)
    def tick(self):
        cv, t = self.cv, time.time() - self.t0
        cv.delete("dyn")
        cx, cy = self.W // 2, 100
        for k, col in enumerate(("#ff4f8b", "#7a3cff", "#4db8ff")):
            r = 58 + 9 * math.sin(t * 2.2 + k * 1.6) + k * 7
            cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline=col, width=2, tags="dyn")
        if self.img is not None:
            cv.create_image(cx, cy, image=self.img, tags="dyn")
        else:
            cv.create_text(cx, cy, text="GF", fill="#f3f0ff", font=("Segoe UI", 28, "bold"), tags="dyn")
        cv.create_text(cx, 192, text="Gardaş FM kuruluyor", fill="#f3f0ff", font=("Segoe UI", 17, "bold"), tags="dyn")
        spin = "◐◓◑◒"[int(t * 6) % 4]
        for i, name in enumerate(STEPS):
            y = 232 + i * 32
            st = self.states[i]
            sym, col = {"bekliyor": ("○", "#6f6a99"), "aktif": (spin, "#ff4f8b"), "bitti": ("✓", "#3ddc97"), "hata": ("✕", "#ff5d73")}[st]
            cv.create_text(150, y, text=sym, fill=col, font=("Segoe UI", 14, "bold"), tags="dyn")
            cv.create_text(185, y, text=name, anchor="w", fill="#f3f0ff" if st != "bekliyor" else "#8a85b5", font=("Segoe UI", 12), tags="dyn")
        txt, tcol = (("Hata: " + self.err), "#ff7a7a") if self.err else (self.detail_text, "#b9b3e0")
        cv.create_text(cx, 372, text=txt, fill=tcol, font=("Segoe UI", 10), width=440, tags="dyn")
        x0, x1, y0, y1 = 60, self.W - 60, 398, 410
        cv.create_rectangle(x0, y0, x1, y1, fill="#1b1540", outline="", tags="dyn")
        if self.pct < 0:
            w = 110
            p = (math.sin(t * 2.4) + 1) / 2
            a = x0 + (x1 - x0 - w) * p
            cv.create_rectangle(a, y0, a + w, y1, fill="#ff4f8b", outline="", tags="dyn")
        else:
            xe = x0 + (x1 - x0) * max(0.0, min(100.0, self.pct)) / 100.0
            cv.create_rectangle(x0, y0, (x0 + xe) / 2, y1, fill="#ff4f8b", outline="", tags="dyn")
            cv.create_rectangle((x0 + xe) / 2, y0, xe, y1, fill="#4db8ff", outline="", tags="dyn")
        el = int(t)
        cv.create_text(cx, 426 if not self.err else 470, text=f"Geçen süre {el // 60:02d}:{el % 60:02d}  ·  ilk kurulum genelde 3-6 dakika sürer" if not self.err else "",
                       fill="#8a85b5", font=("Segoe UI", 9), tags="dyn")
        self.root.after(40, self.tick)


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    if is_ready():                                       # kuruluysa: sadece uygulamayı aç
        if start_app_checked():
            return
        MARK.unlink(missing_ok=True)                     # açılmadı: onarım için kurulumu yeniden çalıştır
    import tkinter as tk
    root = tk.Tk()
    root.title("Gardaş FM Kurulum")
    root.geometry("520x470")
    root.resizable(False, False)
    root.configure(bg="#0a0720")
    logo = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "logo.png"
    try:
        root._ico = tk.PhotoImage(file=str(logo))
        root.iconphoto(True, root._ico)
    except Exception:
        pass
    try:
        ui = InstallUi(root, tk, logo)
    except Exception:
        log(traceback.format_exc())
        ui = SimpleUi(root, tk)

    def worker():
        try:
            install_all(ui)
            ui.detail("Gardaş FM açılıyor...")
            ui.prog(100)
            start_app_checked()
            root.after(0, root.destroy)
        except Exception as ex:
            log(traceback.format_exc())
            root.after(0, lambda: ui.fail(str(ex)[:160], retry, root.destroy))

    def retry():
        ui.err = None
        ui.states = ["bekliyor"] * len(STEPS) if hasattr(ui, "states") else None
        try:
            ui.cv.delete("btn")
        except Exception:
            pass
        threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=worker, daemon=True).start()
    root.mainloop()


if __name__ == "__main__":
    main()
