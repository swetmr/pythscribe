/-
  GENERATED FILE — do not edit by hand.

  The canonical exception-message layer, generated from
  verification/message-table.json by verification/gen-message-data.py.
  CI regenerates this file and fails on any diff, so the C1C3C4
  message model always states the SAME literals the shipped-binding
  differential (message_shipped_binding.py) pins against the real
  `pyths` binary and the CPython oracle (cpython-3.14.7).
-/

namespace MessageData

/-- `zero_div`: "division by zero" -/
def zeroDiv : String := "division by zero"

/-- `zero_neg_pow`: "zero to a negative power" -/
def zeroNegPow : String := "zero to a negative power"

/-- `not_callable`: "'{t}' object is not callable" -/
def notCallable (t : String) : String :=
  "'" ++ t ++ "' object is not callable"

/-- `not_iterable`: "'{t}' object is not iterable" -/
def notIterable (t : String) : String :=
  "'" ++ t ++ "' object is not iterable"

/-- `not_container`: "argument of type '{t}' is not a container or iterable" -/
def notContainer (t : String) : String :=
  "argument of type '" ++ t ++ "' is not a container or iterable"

/-- `no_attribute`: "'{t}' object has no attribute '{a}'" -/
def noAttribute (t : String) (a : String) : String :=
  "'" ++ t ++ "' object has no attribute '" ++ a ++ "'"

/-- `not_subscriptable`: "'{t}' object is not subscriptable" -/
def notSubscriptable (t : String) : String :=
  "'" ++ t ++ "' object is not subscriptable"

/-- `list_index_oor`: "list index out of range" -/
def listIndexOor : String := "list index out of range"

/-- `str_index_oor`: "string index out of range" -/
def strIndexOor : String := "string index out of range"

/-- `key_error`: "'{k}'" -/
def keyError (k : String) : String :=
  "'" ++ k ++ "'"

/-- `overflow_index`: "cannot fit 'int' into an index-sized integer" -/
def overflowIndex : String := "cannot fit 'int' into an index-sized integer"

/-- `unsupported_operand`: "unsupported operand type(s) for {op}: '{a}' and '{b}'" -/
def unsupportedOperand (op : String) (a : String) (b : String) : String :=
  "unsupported operand type(s) for " ++ op ++ ": '" ++ a ++ "' and '" ++ b ++ "'"

/-- `exc_args_pair`: "('{a}', '{b}')" -/
def excArgsPair (a : String) (b : String) : String :=
  "('" ++ a ++ "', '" ++ b ++ "')"

/-- `list_assign_index_oor`: "list assignment index out of range" -/
def listAssignIndexOor : String := "list assignment index out of range"

/-- `float_nan_to_int`: "cannot convert float NaN to integer" -/
def floatNanToInt : String := "cannot convert float NaN to integer"

/-- `float_inf_to_int`: "cannot convert float infinity to integer" -/
def floatInfToInt : String := "cannot convert float infinity to integer"

/-- `negative_shift`: "negative shift count" -/
def negativeShift : String := "negative shift count"

/-- `math_domain`: "math domain error" -/
def mathDomain : String := "math domain error"

/-- `math_range`: "math range error" -/
def mathRange : String := "math range error"

/-- `errno_erange`: "Numerical result out of range" -/
def errnoErange : String := "Numerical result out of range"

/-- `complex_pow_overflow`: "complex exponentiation" -/
def complexPowOverflow : String := "complex exponentiation"

/-- `range_step_zero`: "range() arg 3 must not be zero" -/
def rangeStepZero : String := "range() arg 3 must not be zero"

/-- `float_not_index`: "'float' object cannot be interpreted as an integer" -/
def floatNotIndex : String := "'float' object cannot be interpreted as an integer"

/-- `np_neg_int_pow`: "Integers to negative integer powers are not allowed." -/
def npNegIntPow : String := "Integers to negative integer powers are not allowed."

/-- `substring_not_found`: "substring not found" -/
def substringNotFound : String := "substring not found"

/-- `empty_separator`: "empty separator" -/
def emptySeparator : String := "empty separator"

/-- `slice_step_zero`: "slice step cannot be zero" -/
def sliceStepZero : String := "slice step cannot be zero"

/-- `fill_char`: "The fill character must be exactly one character long" -/
def fillChar : String := "The fill character must be exactly one character long"

/-- `len_none`: "object of type 'NoneType' has no len()" -/
def lenNone : String := "object of type 'NoneType' has no len()"

/-- #565: the generated-raise table -- code → (CPython class, CPython `str(e)`); `none` = the message is
    value-dependent (the operand is formatted into it). -/
def generatedRaise : Nat → Option (String × Option String)
  | 32 => some ("ZeroDivisionError", some zeroDiv)
  | 33 => some ("ZeroDivisionError", some zeroDiv)
  | 34 => some ("ZeroDivisionError", some zeroDiv)
  | 35 => some ("IndexError", some listIndexOor)
  | 36 => some ("IndexError", some listAssignIndexOor)
  | 37 => some ("ValueError", some floatNanToInt)
  | 38 => some ("OverflowError", some floatInfToInt)
  | 39 => some ("ValueError", some negativeShift)
  | 40 => some ("ZeroDivisionError", some zeroNegPow)
  | 41 => some ("ValueError", some mathDomain)
  | 42 => some ("OverflowError", some mathRange)
  | 43 => some ("OverflowError", some ("(34, '" ++ errnoErange ++ "')"))
  | 44 => some ("OverflowError", some complexPowOverflow)
  | 45 => some ("ValueError", some rangeStepZero)
  | 46 => some ("TypeError", some floatNotIndex)
  | 47 => some ("ValueError", some npNegIntPow)
  | 48 => some ("IndexError", some strIndexOor)
  | 49 => some ("ValueError", some substringNotFound)
  | 50 => some ("ValueError", some emptySeparator)
  | 51 => some ("ValueError", some sliceStepZero)
  | 52 => some ("TypeError", some fillChar)
  | 53 => some ("TypeError", some lenNone)
  | 60 => some ("ValueError", none)
  | 61 => some ("OverflowError", none)
  | 62 => some ("OverflowError", none)
  | 63 => some ("IndexError", none)
  | 64 => some ("TypeError", none)
  | 65 => some ("ValueError", none)
  | 66 => some ("TypeError", none)
  | 67 => some ("AttributeError", none)
  | _ => none

#guard generatedRaise 32 = some ("ZeroDivisionError", some "division by zero")
#guard generatedRaise 33 = some ("ZeroDivisionError", some "division by zero")
#guard generatedRaise 34 = some ("ZeroDivisionError", some "division by zero")
#guard generatedRaise 35 = some ("IndexError", some "list index out of range")
#guard generatedRaise 36 = some ("IndexError", some "list assignment index out of range")
#guard generatedRaise 37 = some ("ValueError", some "cannot convert float NaN to integer")
#guard generatedRaise 38 = some ("OverflowError", some "cannot convert float infinity to integer")
#guard generatedRaise 39 = some ("ValueError", some "negative shift count")
#guard generatedRaise 40 = some ("ZeroDivisionError", some "zero to a negative power")
#guard generatedRaise 41 = some ("ValueError", some "math domain error")
#guard generatedRaise 42 = some ("OverflowError", some "math range error")
#guard generatedRaise 43 = some ("OverflowError", some "(34, 'Numerical result out of range')")
#guard generatedRaise 44 = some ("OverflowError", some "complex exponentiation")
#guard generatedRaise 45 = some ("ValueError", some "range() arg 3 must not be zero")
#guard generatedRaise 46 = some ("TypeError", some "'float' object cannot be interpreted as an integer")
#guard generatedRaise 47 = some ("ValueError", some "Integers to negative integer powers are not allowed.")
#guard generatedRaise 48 = some ("IndexError", some "string index out of range")
#guard generatedRaise 49 = some ("ValueError", some "substring not found")
#guard generatedRaise 50 = some ("ValueError", some "empty separator")
#guard generatedRaise 51 = some ("ValueError", some "slice step cannot be zero")
#guard generatedRaise 52 = some ("TypeError", some "The fill character must be exactly one character long")
#guard generatedRaise 53 = some ("TypeError", some "object of type 'NoneType' has no len()")
#guard generatedRaise 60 = some ("ValueError", none)
#guard generatedRaise 61 = some ("OverflowError", none)
#guard generatedRaise 62 = some ("OverflowError", none)
#guard generatedRaise 63 = some ("IndexError", none)
#guard generatedRaise 64 = some ("TypeError", none)
#guard generatedRaise 65 = some ("ValueError", none)
#guard generatedRaise 66 = some ("TypeError", none)
#guard generatedRaise 67 = some ("AttributeError", none)
-- the class codes (1..10) and the custom-class range are never generated codes
#guard (List.range 11).all (fun c => (generatedRaise c).isNone)
#guard (List.range 50).all (fun c => (generatedRaise (100 + c)).isNone)

end MessageData
