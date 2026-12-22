// The identical binary runs on the host, in a namespace, and in a Linux guest.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#ifdef GRAPHICS
#ifdef GLES
#include <GLES3/gl3.h>
#define API EGL_OPENGL_ES_API
#define RENDER_BIT EGL_OPENGL_ES3_BIT
#else
#define GL_GLEXT_PROTOTYPES
#include <GL/gl.h>
#define API EGL_OPENGL_API
#define RENDER_BIT EGL_OPENGL_BIT
#endif
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <gbm.h>
#endif

static int duration;

static double now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) exit(99);
    return t.tv_sec + t.tv_nsec / 1e9;
}

#ifdef GRAPHICS
static double render(const char *node) {
    int fd = open(node, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) exit(20);
    struct gbm_device *device = gbm_create_device(fd);
    if (!device) exit(21);
    EGLDisplay d = eglGetPlatformDisplay(EGL_PLATFORM_GBM_KHR, device, NULL);
    if (!eglInitialize(d, NULL, NULL) || !eglBindAPI(API)) exit(22);
    EGLint attr[] = {EGL_SURFACE_TYPE, 0, EGL_RENDERABLE_TYPE, RENDER_BIT, EGL_NONE};
    EGLConfig cfg;
    EGLint count;
    if (!eglChooseConfig(d, attr, &cfg, 1, &count) || !count) exit(23);
#ifdef GLES
    EGLint version[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
#else
    EGLint *version = NULL;
#endif
    EGLContext ctx = eglCreateContext(d, cfg, EGL_NO_CONTEXT, version);
    if (!ctx || !eglMakeCurrent(d, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx)) exit(24);
    PFNEGLQUERYDISPLAYATTRIBEXTPROC query =
        (PFNEGLQUERYDISPLAYATTRIBEXTPROC)eglGetProcAddress("eglQueryDisplayAttribEXT");
    PFNEGLQUERYDEVICESTRINGEXTPROC info =
        (PFNEGLQUERYDEVICESTRINGEXTPROC)eglGetProcAddress("eglQueryDeviceStringEXT");
    EGLAttrib id = 0;
    if (!query || !info || !query(d, EGL_DEVICE_EXT, &id)) exit(25);
    const char *actual = info((EGLDeviceEXT)id, EGL_DRM_RENDER_NODE_FILE_EXT);
    if (!actual || strcmp(node, actual)) exit(26);
    GLuint fb, color;
    glGenFramebuffers(1, &fb);
    glBindFramebuffer(GL_FRAMEBUFFER, fb);
    glGenRenderbuffers(1, &color);
    glBindRenderbuffer(GL_RENDERBUFFER, color);
    glRenderbufferStorage(GL_RENDERBUFFER, GL_RGBA8, 512, 512);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, color);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) exit(27);
    double start = 0;
    int frame = -16;
    for (; frame < 240 || (duration && now() - start < duration); frame++) {
        if (!frame) {
            puts("PHASE steady");
            start = now();
        }
        glDisable(GL_SCISSOR_TEST);
        glClearColor(frame & 1, 0, 0, 1);
        glClear(GL_COLOR_BUFFER_BIT);
        glEnable(GL_SCISSOR_TEST);
        glClearColor(0, 1, 0, 1);
        for (int i = 0; i < 16; i++) {
            glScissor(1 + (i * 19 + frame + 16) % 440, 1 + i * 24, 64, 64);
            glClear(GL_COLOR_BUFFER_BIT);
        }
        GLubyte pixel[4];
        glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
        if (glGetError() || pixel[0] != 255 * (frame & 1) || pixel[1] || pixel[2]) exit(28);
    }
    double seconds = now() - start;
    printf("STEADY %d %.9f\n", frame, seconds);
    return seconds * 240 / frame;
}
#endif

int main(int argc, char **argv) {
    if (argc < 3 || !getuid() || chdir(getenv("HOME"))) return 2;
    setbuf(stdout, NULL);
    puts("WORK_READY");
    duration = getenv("RUN_SECONDS") ? atoi(getenv("RUN_SECONDS")) : 0;
    if (duration < 0 || duration > 30) return 11;
    alarm(60);
    const char *tag = argv[1];
    size_t len = strlen(tag);
    if (!len || len > 48) return 3;
    char previous[64] = {0};
    int f = open("owner", O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0600);
    int fresh = f >= 0;
    if (fresh) {
        if (write(f, tag, len) != (ssize_t)len || fsync(f) || close(f)) return 4;
    } else if (errno != EEXIST) return 5;
    f = open("owner", O_RDONLY | O_NOFOLLOW);
    if (f < 0 || read(f, previous, 64) != (ssize_t)len || memcmp(previous, tag, len) || close(f)) return 6;
    if (strcmp(argv[2], "native") != 0) {
        int fd = open("/opt/app/write-test", O_CREAT | O_EXCL | O_WRONLY, 0600);
        if (fd >= 0 || (errno != EROFS && errno != EACCES)) return 7;
    }
    double begin = now();
    uint64_t x = 1;
    for (int i = 0; i < 120000000; i++) {
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
    }
    double cpu = now() - begin;
    unsigned char *data = malloc(32u << 20);
    if (!data) return 8;
    for (size_t i = 0; i < (32u << 20); i++) data[i] = (unsigned char)(x + i);
    double io_start = now();
    f = open("sample", O_CREAT | O_TRUNC | O_NOFOLLOW | O_RDWR, 0600);
    if (f < 0 || write(f, data, 4194304) != 4194304 || fsync(f) ||
        pread(f, data + 4194304, 4194304, 0) != 4194304 ||
        memcmp(data, data + 4194304, 4194304) || close(f)) return 9;
    double io_seconds = now() - io_start;
    free(data);
    double graphics = 0;
#ifdef GRAPHICS
    if (argc != 4) return 10;
    puts("PHASE context");
    graphics = render(argv[3]);
#else
    if (duration) {
        puts("PHASE steady");
        double start = now();
        unsigned iterations = 0;
        // A volatile input prevents hoisting the repeated calculation.
        volatile uint64_t seed = 1;
        do {
            uint64_t value = seed;
            for (int i = 0; i < 120000000; i++) {
                value ^= value >> 12;
                value ^= value << 25;
                value ^= value >> 27;
            }
            if (value != x) return 12;
            ++iterations;
        } while (now() - start < duration);
        printf("STEADY %u %.9f\n", iterations, now() - start);
    }
#endif
    printf("WORK_RESULT %s %d %016llx %.9f %.9f %.9f\n", tag, fresh,
           (unsigned long long)x, cpu, graphics, io_seconds);
    return 0;
}
