/* The program inside Peregrine.app. It runs Python within itself, not as another program: macOS gives permissions to
the program that is running, and would otherwise see "python3.13", whatever the app is called.

macOS knows this app by a hash of what is in it, so that a change here, or in Info.plist, makes it ask the user for every
permission again. What changes often stays outside: the code in the checkout, and Python. */
#include <Python.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <limits.h>
#include <mach-o/dyld.h>

#define TEXT_(x) #x
#define TEXT(x) TEXT_(x)
#define LIBRARY "/lib/libpython" TEXT(PY_MAJOR_VERSION) "." TEXT(PY_MINOR_VERSION) ".dylib"
#define NEED(name) __typeof__(&name) p_##name = (__typeof__(&name))dlsym(library, #name); if (!p_##name) fail(dlerror())
#define CHECK(call) do { PyStatus s = (call); if (p_PyStatus_Exception(s)) p_Py_ExitStatusException(s); } while (0)

static void fail(const char *why) {
    fprintf(stderr, "Peregrine cannot start: %s. In its folder, run: ./install-mac.sh\n", why ? why : "unknown");
    exit(1);
}

static void up(char *path) {                /* to the folder that a path is in */
    char *slash = strrchr(path, '/');
    if (slash) *slash = 0;
}

int main(int argc, char **argv) {
    const char *home = getenv("HOME"), *log = getenv("PEREGRINE_LOG"), *had = getenv("PATH");
    char self[PATH_MAX], real[PATH_MAX], file[PATH_MAX + 64], checkout[PATH_MAX], python[PATH_MAX], text[PATH_MAX * 4];
    if (!home) fail("there is no HOME");
    if (log) {                              /* the peregrine command waits for what is said there */
        int out = open(log, O_WRONLY | O_APPEND | O_CREAT, 0600);
        if (out >= 0) {
            dup2(out, 1);
            dup2(out, 2);
            if (out > 2) close(out);
        }
        unsetenv("PEREGRINE_LOG");
    } else {                                /* from Finder, PATH has none of the user's own commands, such as claude and uv */
        snprintf(text, sizeof text, "%s/.local/bin:/opt/homebrew/bin:/usr/local/bin:%s", home, had ? had : "/usr/bin:/bin");
        setenv("PATH", text, 1);
    }

    uint32_t size = sizeof self;
    if (_NSGetExecutablePath(self, &size) || !realpath(self, real)) fail("it does not know where it is");
    up(real);
    snprintf(file, sizeof file, "%s/../Resources/checkout", real);
    FILE *f = fopen(file, "r");
    if (!f || !fgets(checkout, sizeof checkout, f)) fail("it does not know where its code is");
    fclose(f);
    checkout[strcspn(checkout, "\n")] = 0;
    if (chdir(checkout)) fail("its folder has moved");

    snprintf(python, sizeof python, "%s/.local/share/peregrine/app/bin/python", home);
    if (!realpath(python, real)) fail("its Python is gone");
    up(real);
    up(real);
    snprintf(file, sizeof file, "%s%s", real, LIBRARY);
    void *library = dlopen(file, RTLD_NOW | RTLD_GLOBAL);
    if (!library) fail(dlerror());
    NEED(PyConfig_InitPythonConfig);
    NEED(PyConfig_SetBytesString);
    NEED(PyConfig_SetBytesArgv);
    NEED(PyStatus_Exception);
    NEED(Py_ExitStatusException);
    NEED(Py_InitializeFromConfig);
    NEED(Py_RunMain);

    setenv("PEREGRINE_APP", "1", 1);        /* permissions are Peregrine's own: see backends/mac/system.py */
    argv[0] = "-c";                         /* as with python -c: modules are then looked for in the checkout */
    PyConfig config;
    p_PyConfig_InitPythonConfig(&config);
    config.parse_argv = 0;                  /* the options are Peregrine's, not Python's */
    CHECK(p_PyConfig_SetBytesString(&config, &config.executable, python));      /* what it starts itself, and its packages */
    CHECK(p_PyConfig_SetBytesArgv(&config, argc, argv));
    CHECK(p_PyConfig_SetBytesString(&config, &config.run_command, "from peregrine.app import main; main()\n"));
    CHECK(p_Py_InitializeFromConfig(&config));
    return p_Py_RunMain();
}
