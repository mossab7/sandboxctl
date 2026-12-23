#include <errno.h>
#include <fcntl.h>
#include <unistd.h>

int main(void) {
    const char *path = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq";
    char buf[64];
    int fd = open(path, O_RDONLY);
    if (fd < 0 || read(fd, buf, sizeof buf) <= 0) return 1;
    close(fd);
    if (open(path, O_WRONLY) != -1 || errno != EROFS) return 2;
    if (open("/sys/devices/system/cpu/new", O_CREAT|O_WRONLY, 0600) != -1 || errno != EROFS)
        return 3;
    return 0;
}
