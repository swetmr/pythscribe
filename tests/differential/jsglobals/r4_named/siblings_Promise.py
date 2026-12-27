from dataclasses import dataclass
from typing import Optional
class Promise:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Promise(v=7):
            return 'seven'
        case Promise(3):
            return 'three'
        case [Promise(), *_] | Promise():
            return 'other'
    return None
print(pick(Promise(7)), pick(Promise(3)), pick(Promise(1)), pick([Promise(2)]), pick(5))
match Promise():
    case Promise():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Promise
    maybe: Optional[Promise] = None
    many: list[Promise] | None = None
b = Box(Promise(3), Promise(4), [Promise(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Promise(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Promise(), Promise), issubclass(Promise, (Promise, int)), type(Promise()) is Promise, repr(Promise).split('.')[-1])
class Sub(Promise):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Promise))
def ann(x: Promise, y: 'Promise' = None) -> Promise:
    return y or x
print(type(ann(Promise(1))) is Promise, ann(Promise(1), Promise(2)).v)
