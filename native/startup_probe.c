// Signal entry to main without relying on the guest's clock.
#include <unistd.h>

int main(void) {
    return write(STDOUT_FILENO, "R", 1) == 1 ? 0 : 1;
}
