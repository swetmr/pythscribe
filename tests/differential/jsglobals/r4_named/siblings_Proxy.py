from dataclasses import dataclass
from typing import Optional
class Proxy:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Proxy(v=7):
            return 'seven'
        case Proxy(3):
            return 'three'
        case [Proxy(), *_] | Proxy():
            return 'other'
    return None
print(pick(Proxy(7)), pick(Proxy(3)), pick(Proxy(1)), pick([Proxy(2)]), pick(5))
match Proxy():
    case Proxy():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Proxy
    maybe: Optional[Proxy] = None
    many: list[Proxy] | None = None
b = Box(Proxy(3), Proxy(4), [Proxy(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Proxy(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Proxy(), Proxy), issubclass(Proxy, (Proxy, int)), type(Proxy()) is Proxy, repr(Proxy).split('.')[-1])
class Sub(Proxy):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Proxy))
def ann(x: Proxy, y: 'Proxy' = None) -> Proxy:
    return y or x
print(type(ann(Proxy(1))) is Proxy, ann(Proxy(1), Proxy(2)).v)
