
import sys, importlib.util, inspect, traceback
from pathlib import Path
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "_pytest_stub"))
sys.path.insert(0, str(root / "tests"))
T = importlib.util.module_from_spec(
    importlib.util.spec_from_file_location("test_arresthawkes", root / "tests" / "test_arresthawkes.py"))
T.__module__ = "test_arresthawkes"
importlib.util.spec_from_file_location(
    "test_arresthawkes", root / "tests" / "test_arresthawkes.py").loader.exec_module(T)

design = None
for n, f in vars(T).items():
    if callable(f) and getattr(f, "_is_fixture", False):
        design = f()
npass = nfail = 0
fails = []
for n, f in sorted(vars(T).items()):
    if not n.startswith("test_") or not callable(f):
        continue
    cases = [({}, "")]
    if hasattr(f, "_params"):
        pname, values = f._params
        cases = [({pname: v}, f"[{v}]") for v in values]
    for kw, tag in cases:
        args = {}
        for arg in inspect.signature(f).parameters:
            if arg == "design":
                args[arg] = design
            elif arg in kw:
                args[arg] = kw[arg]
        try:
            f(**args)
            npass += 1
            print("  PASS", n + tag)
        except Exception as e:
            nfail += 1
            fails.append((n + tag, repr(e)))
            print("  FAIL", n + tag, ":", repr(e)[:160])
print(f"\n{npass} passed, {nfail} failed")
for n, e in fails:
    print("  ", n, e[:200])
sys.exit(0 if nfail == 0 else 1)
