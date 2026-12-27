# J1 r3 perf guard: the method-call hot path (plain, defaulted, keyword-only default, classmethod
# receiver construct, staticmethod, user-decorated) must not slow down. Run by run_bench.py on two
# binaries (main vs head); prints a checksum so both runs are checked for the same value.
def deco(f):
    return f


class P:
    scale = 3

    def __init__(self, v):
        self.v = v

    def plain(self, x):
        return self.v + x

    def defaulted(self, x, k=2):
        return self.v * k + x

    def kwonly(self, x, *, k=[1]):
        return x + len(k)

    @classmethod
    def make(cls, v):
        return cls(v)

    @staticmethod
    def st(x, y=1):
        return x - y

    @deco
    def decorated(self, x):
        return x ^ self.v


def run(n):
    p = P(5)
    acc = 0
    for i in range(n):
        acc += p.plain(i)
        acc += p.defaulted(i)
        acc += p.kwonly(i)
        acc += P.st(i)
        acc += p.decorated(i)
        if i % 64 == 0:
            acc += P.make(i).v
    return acc


print(run(2_000_000))
