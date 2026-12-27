class AssertionError(Exception):
    pass
try:
    assert 1 == 2, 'm'
except Exception as e:
    print(type(e).__name__, e, type(e) is AssertionError)
