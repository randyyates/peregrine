"""What CoreAudio knows about microphones, and about who is using them. Standard library only."""
import ctypes, struct

SYSTEM = 1                                  # the object that everything else hangs on
ALLOWED, NOT_ASKED = 3, 0                   # what permission() gives; anything else is a no
_libraries = {}


class Address(ctypes.Structure):
    _fields_ = [("what", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def _library(name):
    if name not in _libraries:
        _libraries[name] = ctypes.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")
    return _libraries[name]


def _code(four):
    return struct.unpack(">I", four.encode())[0]


def get(thing, what):
    """A property of a CoreAudio object, by its four-letter name: a list of numbers, or a text for "lnam". None if it
    has none."""
    audio = _library("CoreAudio")
    address = Address(_code(what), _code("inpt" if what in ("stm#", "slay") else "glob"), 0)
    size = ctypes.c_uint32()
    if audio.AudioObjectGetPropertyDataSize(ctypes.c_uint32(thing), ctypes.byref(address), 0, None, ctypes.byref(size)):
        return None
    data = ctypes.create_string_buffer(size.value)
    if audio.AudioObjectGetPropertyData(ctypes.c_uint32(thing), ctypes.byref(address), 0, None, ctypes.byref(size), data):
        return None
    if what != "lnam":
        return list(struct.unpack(f"{size.value // 4}i", data.raw[:size.value // 4 * 4]))
    foundation, text = _library("CoreFoundation"), ctypes.c_void_p.from_buffer(data)
    out = ctypes.create_string_buffer(1024)
    fits = foundation.CFStringGetCString(text, out, ctypes.c_long(len(out)), ctypes.c_uint32(0x08000100))   # UTF-8
    foundation.CFRelease(text)
    return out.value.decode() if fits else None


def default_input():
    """The name of the default microphone, or None."""
    device = get(SYSTEM, "dIn ")
    return (get(device[0], "lnam") if device and device[0] else None) or None


def default_output():
    """The default speaker, as a number, or None."""
    return (get(SYSTEM, "dOut") or [None])[0]


def channels(name):
    """How many channels the microphone of this name has; 1 if there is none."""
    for d in get(SYSTEM, "dev#") or []:
        if get(d, "lnam") == name and (layout := get(d, "slay")):   # an AudioBufferList: a count, then [channels, bytes, address] each
            return max(1, sum(layout[2::4][:layout[0]]))
    return 1


def inputs():
    """The names of every microphone there is."""
    return [name for d in get(SYSTEM, "dev#") or [] if get(d, "stm#") and (name := get(d, "lnam"))]


def recording():
    """The process ids of the programs that are using a microphone now (known from macOS 14 on)."""
    return [pid[0] for p in get(SYSTEM, "prs#") or [] if (get(p, "piri") or [0])[0] and (pid := get(p, "ppid"))]


def permission():
    """Whether macOS lets this program, or the app it was started from, use the microphone."""
    _library("AVFoundation")
    objc = ctypes.CDLL("/usr/lib/libobjc.dylib")
    objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p

    def send(to, message, kind, argument, result):
        call = ctypes.CFUNCTYPE(result, ctypes.c_void_p, ctypes.c_void_p, kind)(("objc_msgSend", objc))
        return call(objc.objc_getClass(to), objc.sel_registerName(message), argument)
    sound = send(b"NSString", b"stringWithUTF8String:", ctypes.c_char_p, b"soun", ctypes.c_void_p)
    return send(b"AVCaptureDevice", b"authorizationStatusForMediaType:", ctypes.c_void_p, sound, ctypes.c_long)
