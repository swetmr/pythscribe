from importlib import import_module

def load(name):
    return import_module(name)

print('ready')
def setp():
    global Promise
    Promise = 7
setp()
print(Promise)
