// Exercise only this disposable guest. No outbound connections.
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <stdlib.h>
#include <sys/file.h>
#include <unistd.h>

int main(int argc, char **argv) {
    alarm(25);
    if (argc != 2 || getuid() == 0 || chdir(getenv("HOME"))) return 1;
    int second = argv[1][0] == '1';
    if (access(second ? "owner-1" : "owner-0", R_OK) ||
        !access(second ? "owner-0" : "owner-1", F_OK)) return 2;
    const char *blocked[] = {"/dev/dri", "/dev/kvm", "/dev/snd", "/dev/input",
                             "/run/docker.sock", "/run/dbus/system_bus_socket"};
    for (unsigned i=0; i<sizeof(blocked)/sizeof(*blocked); ++i)
        if (!access(blocked[i], F_OK) || errno != ENOENT) return 3;
    int fd = open("/opt/app/forbidden", O_CREAT|O_EXCL|O_WRONLY, 0600);
    if (fd >= 0 || (errno != EROFS && errno != EACCES)) return 4;
    struct ifaddrs *interfaces;
    if (getifaddrs(&interfaces)) return 5;
    for (struct ifaddrs *i=interfaces; i; i=i->ifa_next)
        if (!(i->ifa_flags & IFF_LOOPBACK)) return 6;
    freeifaddrs(interfaces);
    pid_t child = fork();
    if (child < 0) return 7;
    if (child == 0) {
        alarm(25);
        fd = open("held", O_RDWR|O_CREAT|O_EXCL, 0600);
        if (fd < 0 || flock(fd, LOCK_EX|LOCK_NB)) return 8;
        int marker = open("ready", O_WRONLY|O_CREAT|O_EXCL, 0600);
        if (marker < 0 || close(marker)) return 9;
    }
    for (;;) pause();
}
