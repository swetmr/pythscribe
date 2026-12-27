from importlib import import_module
name = 'js' + 'on'
m = import_module(name)
print(type(m).__name__)
import math as Promise
print(Promise.floor(2.5))
