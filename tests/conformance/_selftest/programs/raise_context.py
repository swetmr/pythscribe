print("before")
try:
    1 / 0
except ZeroDivisionError:
    raise ValueError("while handling")
