class Error(Exception):
    pass

class NotFound(Error):
    pass

def get(k):
    raise NotFound(k)

try:
    get('a')
except Error as e:
    print(type(e).__name__, e.args)
