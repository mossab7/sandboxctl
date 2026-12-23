// Opt-in connectivity check. No HTTP request, game client or credentials.
#include <netdb.h>
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <stdio.h>
#include <sys/socket.h>
#include <unistd.h>

#ifdef APPSBX_ONLINE_GLX
int online_check(void) {
#else
int main(void) {
#endif
    const char *host = "www.ankama.com";
    alarm(25);
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_STREAM};
    struct addrinfo *list = NULL;
    int status = getaddrinfo(host, "443", &hints, &list);
    if (status) {
        fprintf(stderr, "DNS failed: %s\n", gai_strerror(status));
        return 40;
    }
    puts("PASS guest IPv4 DNS");
    fflush(stdout);
    int fd = -1;
    for (struct addrinfo *p = list; p; p = p->ai_next) {
        fd = socket(p->ai_family, p->ai_socktype, p->ai_protocol);
        if (fd < 0) continue;
        if (!connect(fd, p->ai_addr, p->ai_addrlen)) break;
        close(fd);
        fd = -1;
    }
    freeaddrinfo(list);
    if (fd < 0) { perror("TCP connection"); return 41; }
    SSL_CTX *ctx = SSL_CTX_new(TLS_client_method());
    if (!ctx || !SSL_CTX_load_verify_locations(ctx, "/opt/app/ca.pem", NULL)) return 42;
    SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
    SSL *tls = SSL_new(ctx);
    if (!tls || !SSL_set_fd(tls, fd) || !SSL_set_tlsext_host_name(tls, host) ||
        !SSL_set1_host(tls, host) || SSL_connect(tls) != 1 ||
        SSL_get_verify_result(tls) != X509_V_OK) {
        ERR_print_errors_fp(stderr);
        return 43;
    }
    printf("PASS verified %s connection to %s\n", SSL_get_version(tls), host);
    SSL_shutdown(tls);
    SSL_free(tls);
    SSL_CTX_free(ctx);
    close(fd);
    return 0;
}
