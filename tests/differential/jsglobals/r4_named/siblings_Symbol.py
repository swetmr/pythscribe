from dataclasses import dataclass
from typing import Optional
class Symbol:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Symbol(v=7):
            return 'seven'
        case Symbol(3):
            return 'three'
        case [Symbol(), *_] | Symbol():
            return 'other'
    return None
print(pick(Symbol(7)), pick(Symbol(3)), pick(Symbol(1)), pick([Symbol(2)]), pick(5))
match Symbol():
    case Symbol():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Symbol
    maybe: Optional[Symbol] = None
    many: list[Symbol] | None = None
b = Box(Symbol(3), Symbol(4), [Symbol(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Symbol(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Symbol(), Symbol), issubclass(Symbol, (Symbol, int)), type(Symbol()) is Symbol, repr(Symbol).split('.')[-1])
class Sub(Symbol):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Symbol))
def ann(x: Symbol, y: 'Symbol' = None) -> Symbol:
    return y or x
print(type(ann(Symbol(1))) is Symbol, ann(Symbol(1), Symbol(2)).v)
