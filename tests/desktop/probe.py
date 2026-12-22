import ctypes, io, os, subprocess, sys, tempfile, time, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
T0 = time.time(); P = lambda *a: print(f"{time.time()-T0:6.2f}", *a, flush=True)
sys.coinit_flags = 0
from chronos import computer
computer.dpi_aware(); u = computer.user32
P("screen", u.GetSystemMetrics(0), u.GetSystemMetrics(1), "monitors", u.GetSystemMetrics(80), sys.version.split()[0], sys.getwindowsversion())
log = Path(tempfile.gettempdir()) / "chronos-probe.txt"; log.unlink(missing_ok=True)
p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File", str(Path(__file__).with_name("window.ps1")), "-Log", str(log)])
for _ in range(100):
    if log.exists(): break
    time.sleep(.2)
time.sleep(1); P("log", log.read_text() if log.exists() else None)
wins = computer.list_windows(); P("windows", [(w.app, w.title, w.focused) for w in wins])
w = next((w for w in wins if w.title == "Chronos test window"), None)
def step(name):
    def d(f):
        try: a = time.time(); r = f(); P(f"== {name} ({time.time()-a:.2f}s)", r)
        except Exception: P(f"== {name} FAILED"); traceback.print_exc(file=sys.stdout)
    return d
@step("focus")
def _(): return computer.focus(w.hwnd)
@step("grab")
def _():
    text, data, mime = computer.look("Chronos test window"); Path("probe.png").write_bytes(data); return text, len(data)
import comtypes, comtypes.client
UIA = None
@step("uia load")
def _():
    global UIA, auto
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as U
    UIA = U; auto = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation2)
    auto.ConnectionTimeout, auto.TransactionTimeout = 2000, 5000
    return [n for n in dir(U) if n.startswith("IUIAutomation") and "Pattern" in n][:60]
PROPS = "ControlType Name AutomationId BoundingRectangle IsEnabled IsOffscreen IsPassword ClassName RuntimeId ValueValue ValueIsReadOnly ToggleToggleState SelectionItemIsSelected ExpandCollapseExpandCollapseState IsInvokePatternAvailable IsValuePatternAvailable IsTogglePatternAvailable IsSelectionItemPatternAvailable IsExpandCollapsePatternAvailable IsTextPatternAvailable IsScrollItemPatternAvailable IsLegacyIAccessiblePatternAvailable".split()
def tree(hwnd, view="Control"):
    cr = auto.CreateCacheRequest()
    for n in PROPS: cr.AddProperty(getattr(UIA, f"UIA_{n}PropertyId"))
    cr.TreeScope = UIA.TreeScope_Subtree
    cr.TreeFilter = auto.ControlViewCondition
    root = auto.ElementFromHandleBuildCache(hwnd, cr); out = []
    def walk(e, d):
        out.append((d, e)); kids = e.GetCachedChildren()
        if kids:
            for i in range(kids.Length): walk(kids.GetElement(i), d + 1)
    walk(root, 0); return out
def show(e): return {n: e.GetCachedPropertyValue(getattr(UIA, f"UIA_{n}PropertyId")) for n in PROPS}
@step("tree")
def _():
    t = tree(w.hwnd)
    for d, e in t: s = show(e); print("  " * d, s["ControlType"], repr(s["Name"]), {k: v for k, v in s.items() if v not in (None, "", False) and k not in ("ControlType", "Name")})
    return len(t)
def find(name, ct=None):
    return next(e for d, e in tree(w.hwnd) if e.CachedName == name and (ct is None or e.CachedControlType == ct))
def pat(e, n): return e.GetCurrentPattern(getattr(UIA, f"UIA_{n}PatternId")).QueryInterface(getattr(UIA, f"IUIAutomation{n}Pattern"))
@step("set value")
def _(): pat(find("Full name", 50004), "Value").SetValue("Ada Lovelace"); return pat(find("Full name", 50004), "Value").CurrentValue
@step("password value")
def _(): return repr(pat(find("Password", 50004), "Value").CurrentValue)
@step("toggle")
def _(): pat(find("Send me updates"), "Toggle").Toggle(); return pat(find("Send me updates"), "Toggle").CurrentToggleState
@step("select list item")
def _(): pat(find("Green"), "SelectionItem").Select(); return pat(find("Green"), "SelectionItem").CurrentIsSelected
@step("combo")
def _():
    c = pat(find("Country", 50003), "ExpandCollapse"); c.Expand(); time.sleep(.3)
    pat(find("Nepal"), "SelectionItem").Select(); c.Collapse(); return pat(find("Country", 50003), "Value").CurrentValue
@step("invoke")
def _(): pat(find("Save"), "Invoke").Invoke(); time.sleep(.3); return log.read_text()
@step("ocr")
def _():
    from PIL import Image
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode
    from winrt.windows.storage.streams import DataWriter
    P("languages", [l.language_tag for l in OcrEngine.available_recognizer_languages], "max", OcrEngine.max_image_dimension)
    eng = OcrEngine.try_create_from_user_profile_languages(); P("engine", eng and eng.recognizer_language.language_tag)
    rect = computer.wintypes.RECT(); u.GetWindowRect(w.hwnd, ctypes.byref(rect))
    img = computer._grab_window(w.hwnd, (rect.left, rect.top, rect.right, rect.bottom), computer._frame(w.hwnd)).convert("RGBA")
    r, g, b, a = img.split(); raw = Image.merge("RGBA", (b, g, r, a)).tobytes()
    dw = DataWriter(); dw.write_bytes(raw); bmp = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height)
    import asyncio
    async def go(): return await eng.recognize_async(bmp)
    a0 = time.time(); res = asyncio.run(go()); P("ocr took", time.time() - a0)
    return [(l.text, [(x.text, x.bounding_rect.x, x.bounding_rect.y, x.bounding_rect.width, x.bounding_rect.height) for x in l.words][:1]) for l in res.lines]
@step("notepad")
def _():
    subprocess.Popen(["notepad.exe"]); time.sleep(3); n = computer.find_window("notepad")[0]; t = tree(n.hwnd)
    return n, len(t), [(show(e)["ControlType"], e.CachedName, show(e)["ClassName"]) for _, e in t][:40]
@step("edge page")
def _():
    page = Path(tempfile.gettempdir()) / "form.html"
    page.write_text("<title>Form page</title><h1>Sign up</h1><label>City <input id=c></label><label>Secret <input type=password value=zzz></label><p>Some words to read on the page.</p><button onclick=\"document.title='Pressed '+c.value\">Send form</button><a href='#x'>A link</a>")
    exe = next(x for x in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe") if os.path.exists(x))
    subprocess.Popen([exe, "--no-first-run", "--user-data-dir=" + tempfile.mkdtemp(), "--new-window", page.as_uri()])
    for i in range(20):
        time.sleep(1); n = next((x for x in computer.list_windows() if "Form page" in x.title), None)
        if not n: continue
        a = time.time(); t = tree(n.hwnd); names = [e.CachedName for _, e in t]; P("edge try", i, len(t), f"{time.time()-a:.2f}s")
        if "Send form" in names: break
    return [(show(e)["ControlType"], e.CachedName, show(e)["ValueValue"], show(e)["IsPassword"]) for _, e in t]
p.kill()
