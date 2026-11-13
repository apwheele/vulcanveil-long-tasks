
import contextlib

class _Approx:
    def __init__(self, v, rel=1e-6, abs=1e-12):
        self.v, self.rel, self.abs = v, rel, abs
    def __eq__(self, other):
        return abs(other - self.v) <= max(self.abs, self.rel * max(abs(self.v), abs(other)))

def approx(v, rel=1e-6, abs=1e-12):
    return _Approx(v, rel, abs)

def fixture(*a, **k):
    def deco(f):
        f._is_fixture = True
        return f
    if a and callable(a[0]):
        a[0]._is_fixture = True
        return a[0]
    return deco

class _Mark:
    def parametrize(self, name, values):
        def deco(f):
            f._params = (name, values)
            return f
        return deco
    def __getattr__(self, k):
        return lambda *a, **kw: (lambda f: f)

mark = _Mark()
