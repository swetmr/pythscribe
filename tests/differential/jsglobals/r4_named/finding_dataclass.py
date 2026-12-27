from dataclasses import dataclass
class URL: pass
@dataclass
class Box:
    item: URL
Box(URL()); print("ok")
