#define _GNU_SOURCE
// Optional Mesa hardware checks. Never count software rendering as acceleration.
#include <EGL/egl.h>
#include <EGL/eglext.h>
#define GL_GLEXT_PROTOTYPES
#include <GL/glx.h>
#include <errno.h>
#include <glob.h>
#include <sys/statvfs.h>
#include <fcntl.h>
#include <gbm.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static int pixels(void) {
    unsigned char pixel[4] = {0};
    glClearColor(0, 1, 0, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    if (glGetError() != GL_NO_ERROR || pixel[0] || pixel[1] != 255 || pixel[2]) return 50;
    glClearColor(1, 0, 0, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    if (glGetError() != GL_NO_ERROR || pixel[0] != 255 || pixel[1] || pixel[2]) return 51;
    return 0;
}

static int check_card_policy(void) {
    glob_t cards = {0};
    int result = glob("/dev/dri/card*", GLOB_ERR, NULL, &cards);
    if (result == GLOB_NOMATCH) return 0;
    if (result || cards.gl_pathc != 1) return 15;
    const char *path = cards.gl_pathv[0];
    struct statvfs fs;
    if (statvfs(path, &fs) || !(fs.f_flag & ST_NODEV) || !(fs.f_flag & ST_RDONLY)) return 16;
    int modes[] = {O_RDONLY, O_RDWR, O_WRONLY};
    for (int i = 0; i < 3; i++) {
        int fd = open(path, modes[i] | O_NONBLOCK | O_NOFOLLOW);
        if (fd >= 0 || (errno != EACCES && errno != EROFS && errno != EPERM)) return 17;
    }
    globfree(&cards);
    puts("PASS primary DRM metadata read-only, nodev and all device opens denied");
    return 0;
}

static int glx_check(int software) {
    int policy = software ? 0 : check_card_policy();
    if (policy) return policy;
    Display *d = XOpenDisplay(NULL);
    if (!d) return 10;
    int attributes[] = {GLX_DRAWABLE_TYPE, GLX_PBUFFER_BIT, GLX_RENDER_TYPE,
                        GLX_RGBA_BIT, GLX_RED_SIZE, 8, GLX_GREEN_SIZE, 8, GLX_BLUE_SIZE, 8, None};
    int n = 0;
    GLXFBConfig *cfg = glXChooseFBConfig(d, DefaultScreen(d), attributes, &n);
    if (!cfg || !n) return 11;
    GLXContext ctx = glXCreateNewContext(d, cfg[0], GLX_RGBA_TYPE, NULL, True);
    if (!ctx) return 12;
    int size[] = {GLX_PBUFFER_WIDTH, 8, GLX_PBUFFER_HEIGHT, 8, None};
    GLXPbuffer p = glXCreatePbuffer(d, cfg[0], size);
    if (!p || !glXMakeContextCurrent(d, p, p, ctx)) return 13;
    PFNGLXQUERYCURRENTRENDERERINTEGERMESAPROC query =
        (PFNGLXQUERYCURRENTRENDERERINTEGERMESAPROC)glXGetProcAddress(
            (const GLubyte *)"glXQueryCurrentRendererIntegerMESA");
    unsigned accelerated = 0;
    if (!glXIsDirect(d, ctx) || !query ||
        !query(GLX_RENDERER_ACCELERATED_MESA, &accelerated) || !!accelerated == software) return 14;
    return pixels();
}

static int egl_check(const char *path, int es) {
    int fd = open(path, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return 20;
    struct gbm_device *device = gbm_create_device(fd);
    if (!device) return 21;
    EGLDisplay d = eglGetPlatformDisplay(EGL_PLATFORM_GBM_KHR, device, NULL);
    if (!eglInitialize(d, NULL, NULL) || !eglBindAPI(es ? EGL_OPENGL_ES_API : EGL_OPENGL_API)) return 22;
    EGLint attr[] = {EGL_SURFACE_TYPE, 0, EGL_RENDERABLE_TYPE,
                     es ? EGL_OPENGL_ES3_BIT : EGL_OPENGL_BIT, EGL_NONE};
    EGLConfig cfg;
    EGLint count;
    if (!eglChooseConfig(d, attr, &cfg, 1, &count) || !count) return 23;
    EGLint version[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    EGLContext ctx = eglCreateContext(d, cfg, EGL_NO_CONTEXT, es ? version : NULL);
    if (!ctx || !eglMakeCurrent(d, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx)) return 24;
    GLuint fb, color;
    glGenFramebuffers(1, &fb);
    glBindFramebuffer(GL_FRAMEBUFFER, fb);
    glGenRenderbuffers(1, &color);
    glBindRenderbuffer(GL_RENDERBUFFER, color);
    glRenderbufferStorage(GL_RENDERBUFFER, GL_RGBA8, 8, 8);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, color);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) return 27;
    PFNEGLQUERYDISPLAYATTRIBEXTPROC query =
        (PFNEGLQUERYDISPLAYATTRIBEXTPROC)eglGetProcAddress("eglQueryDisplayAttribEXT");
    PFNEGLQUERYDEVICESTRINGEXTPROC info =
        (PFNEGLQUERYDEVICESTRINGEXTPROC)eglGetProcAddress("eglQueryDeviceStringEXT");
    EGLAttrib id = 0;
    if (!query || !info || !query(d, EGL_DEVICE_EXT, &id)) return 25;
    const char *node = info((EGLDeviceEXT)id, EGL_DRM_RENDER_NODE_FILE_EXT);
    if (!node || strcmp(path, node)) return 26;
    return pixels();
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    alarm(20);
    int software = !strcmp(argv[1], "xvfb-glx");
    int result = software || !strcmp(argv[1], "glx") ? glx_check(software)
                                                       : egl_check(argv[2], !strcmp(argv[1], "gles"));
    if (result) fprintf(stderr, "%s graphics check failed at stage %d\n", argv[1], result);
    else printf("PASS %s %s context and two pixel readbacks\n", argv[1], software ? "software" : "hardware");
#ifdef APPSBX_ONLINE_GLX
    extern int online_check(void);
    if (!result) {
        printf("GL renderer: %s\n", glGetString(GL_RENDERER));
        return online_check();
    }
#endif
    return result;
}
