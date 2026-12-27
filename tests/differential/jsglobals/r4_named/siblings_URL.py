from dataclasses import dataclass
from typing import Optional
class URL:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case URL(v=7):
            return 'seven'
        case URL(3):
            return 'three'
        case [URL(), *_] | URL():
            return 'other'
    return None
print(pick(URL(7)), pick(URL(3)), pick(URL(1)), pick([URL(2)]), pick(5))
match URL():
    case URL():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: URL
    maybe: Optional[URL] = None
    many: list[URL] | None = None
b = Box(URL(3), URL(4), [URL(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(URL(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(URL(), URL), issubclass(URL, (URL, int)), type(URL()) is URL, repr(URL).split('.')[-1])
class Sub(URL):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), URL))
def ann(x: URL, y: 'URL' = None) -> URL:
    return y or x
print(type(ann(URL(1))) is URL, ann(URL(1), URL(2)).v)
