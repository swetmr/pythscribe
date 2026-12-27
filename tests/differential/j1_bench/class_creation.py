# J1 r4 perf guard: REPEATED class creation (the class statement runs inside a loop, so every
# iteration pays __pyClassOpen + the body walk + __pyClassClose) and calls on the fresh classes,
# including the keyword-call shapes PLAN_J1_r4 (b) reroutes (`f(*a, **k)`, `f(*a, k=v)`, ctor
# keywords). Prints a checksum so main and head are checked for the same value.
def deco(f):
    return f


class Base:
    def who(self):
        return 1


class Mixin:
    def mix(self):
        return 2


def wrap(f):
    def inner(*args, **kwargs):
        return f(*args, **kwargs)
    return inner


@wrap
def add(a, b=0, *, c=0):
    return a + b + c


def make(i):
    class C(Base, Mixin):
        tag = i

        def __init__(self, v, w=1):
            self.v = v
            self.w = w

        def plain(self, x):
            return self.v + x

        def defaulted(self, x, k=2):
            return self.v * k + x

        def __eq__(self, o):
            return isinstance(o, C) and o.v == self.v

        @classmethod
        def build(cls, v):
            return cls(v, w=2)

        @staticmethod
        def st(x, y=1):
            return x - y

        @deco
        def decorated(self, x):
            return x ^ self.v

    return C


def run(n):
    acc = 0
    args = [3]
    kw = {"c": 1}
    for i in range(n):
        C = make(i)
        o = C.build(i)
        acc += o.plain(1) + o.defaulted(2) + C.st(5) + o.decorated(3) + o.who() + o.mix() + C.tag
        acc += add(*args, **kw) + add(*args, c=2) + add(1, b=2)
        acc += C(*args, **{"w": 4}).w
        acc += 1 if o == C.build(i) else 0
    return acc


print(run(20000))
