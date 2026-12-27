class URL: pass
match URL():
    case URL(): print(1)
    case _: print(0)
