"""What CoreAudio knows about microphones and about who is using them, and its queue for playing sound. Standard library only."""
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


def audible():
    """Whether sound is switched on. It is off while the Mac sleeps, also when it wakes for a few seconds to do its own work."""
    return bool(_library("IOKit").IOPMConnectionGetSystemCapabilities() & 4)        # kIOPMSystemCapabilityAudio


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


class Format(ctypes.Structure):
    _fields_ = [("rate", ctypes.c_double)] + [(name, ctypes.c_uint32) for name in (
        "kind", "flags", "packet_bytes", "packet_frames", "frame_bytes", "channels", "bits", "reserved")]


class Piece(ctypes.Structure):
    _fields_ = [("room", ctypes.c_uint32), ("data", ctypes.c_void_p), ("size", ctypes.c_uint32), ("user", ctypes.c_void_p),
                ("packet_room", ctypes.c_uint32), ("packets", ctypes.c_void_p), ("packet_count", ctypes.c_uint32)]


Taken = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(Piece))


class Queue:
    """Plays sound (one channel, 16 bits) on the default speaker, and moves along when that changes. The system plays what is
    in the queue by itself. back(bytes) is called on a thread of the system's when it has taken a piece."""
    def __init__(self, rate, size, back):
        self.size, self.free, self.queue = size, [], ctypes.c_void_p()

        def taken(user, queue, piece):
            self.free.append(piece)
            back(piece.contents.size)
        self.taken = Taken(taken)           # kept: the system calls it until close()
        format = Format(rate, _code("lpcm"), 4 | 8, 2, 1, 2, 1, 16, 0)          # whole numbers with a sign, packed
        self._do("NewOutput", ctypes.byref(format), self.taken, None, None, None, ctypes.c_uint32(0), ctypes.byref(self.queue))
        try:
            self._do("Start", self.queue, None)
        except OSError:
            self.close()
            raise

    def _do(self, name, *args):
        error = getattr(_library("AudioToolbox"), "AudioQueue" + name)(*args)
        if error:
            raise OSError(f"the speaker does not play: {name} gave {error}")

    def put(self, sound):
        """Add a piece of at most size bytes."""
        piece = self.free.pop() if self.free else ctypes.POINTER(Piece)()
        if not piece:
            self._do("AllocateBuffer", self.queue, ctypes.c_uint32(self.size), ctypes.byref(piece))
        ctypes.memmove(piece.contents.data, sound, len(sound))
        piece.contents.size = len(sound)
        self._do("EnqueueBuffer", self.queue, piece, ctypes.c_uint32(0), None)

    def finish(self):
        """Stop once everything has been heard: running() tells when."""
        self._do("Flush", self.queue)
        self._do("Stop", self.queue, ctypes.c_ubyte(0))

    def running(self):
        on, size = ctypes.c_uint32(), ctypes.c_uint32(4)
        self._do("GetProperty", self.queue, ctypes.c_uint32(_code("aqrn")), ctypes.byref(on), ctypes.byref(size))
        return bool(on.value)

    def close(self):
        """Silence, at once."""
        self._do("Dispose", self.queue, ctypes.c_ubyte(1))
