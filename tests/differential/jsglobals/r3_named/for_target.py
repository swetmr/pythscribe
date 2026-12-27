for ValueError in [None]:
    class K:
        def pm(self):
            return 1
    try:
        _r = (K().pm(), repr(ValueError))
    except Exception as _e:
        _r = ('EXC', type(_e).__name__, str(_e))
print(_r)
