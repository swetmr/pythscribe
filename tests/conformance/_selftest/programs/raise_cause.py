print("before")
try:
    1 / 0
except ZeroDivisionError as e:
    raise KeyError("k") from e
