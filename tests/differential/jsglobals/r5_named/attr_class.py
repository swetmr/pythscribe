class AttributeError(Exception):
    pass
try:
    class T:
        @staticmethod
        def m():
            return 1

        @m.setter
        def m(self, v):
            pass
except Exception as e:
    print(type(e).__name__, type(e) is AttributeError)
