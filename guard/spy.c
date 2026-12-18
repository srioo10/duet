/* Loaded into every process in the shadow run (LD_PRELOAD). Logs what the command tries to do, one JSON line per event, to $DUET_SPY_LOG.
   Programs started, network connects, device and watched-file opens, signals. Statically linked programs bypass it; the guard asks in that case. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <sys/syscall.h>

static char *saved[8];
static void put(const char *s, char *out, size_t *n, size_t cap) {          /* JSON string body */
    for (; *s && *n + 7 < cap; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') { out[(*n)++] = '\\'; out[(*n)++] = c; }
        else if (c < 0x20) *n += snprintf(out + *n, cap - *n, "\\u%04x", c);
        else out[(*n)++] = c;
    }
}

static void emit(const char *kind, const char *a, char *const argv[], const char *extra) {
    const char *path = getenv("DUET_SPY_LOG"); if (!path && saved[1]) path = saved[1] + strlen("DUET_SPY_LOG="); if (!path) return;
    int e = errno; char buf[8192]; size_t n = 0;
    n += snprintf(buf, sizeof buf, "{\"pid\":%d,\"kind\":\"%s\",\"what\":\"", getpid(), kind); put(a ? a : "", buf, &n, sizeof buf - 64);
    n += snprintf(buf + n, sizeof buf - n, "\""); 
    if (argv) { n += snprintf(buf + n, sizeof buf - n, ",\"argv\":["); for (int i = 0; argv[i] && n < sizeof buf - 64; i++) { n += snprintf(buf + n, sizeof buf - n, "%s\"", i ? "," : ""); put(argv[i], buf, &n, sizeof buf - 64); n += snprintf(buf + n, sizeof buf - n, "\""); } n += snprintf(buf + n, sizeof buf - n, "]"); }
    if (extra) { n += snprintf(buf + n, sizeof buf - n, ",\"extra\":\""); put(extra, buf, &n, sizeof buf - 8); n += snprintf(buf + n, sizeof buf - n, "\""); }
    n += snprintf(buf + n, sizeof buf - n, "}\n");
    int fd = (int)syscall(SYS_openat, AT_FDCWD, path, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
    if (fd >= 0) { (void)!write(fd, buf, n); close(fd); }
    errno = e;
}

static int watched(const char *p) {
    if (!p) return 0;
    if (!strncmp(p, "/dev/", 5) && strcmp(p, "/dev/null") && strcmp(p, "/dev/tty") && strncmp(p, "/dev/fd/", 8) && strcmp(p, "/dev/urandom") && strcmp(p, "/dev/random") && strcmp(p, "/dev/zero")) return 1;
    const char *w = getenv("DUET_WATCH"); if (!w) return 0;                 /* colon-separated substrings, e.g. kaggle.json:.ssh/id_ */
    char tmp[1024]; snprintf(tmp, sizeof tmp, "%s", w);
    for (char *s = strtok(tmp, ":"); s; s = strtok(NULL, ":")) if (*s && strstr(p, s)) return 1;
    return 0;
}

/* The spy keeps itself loaded: if a command clears the environment (env -i, a fresh envp), put our variables back. */
static const char *KEEP[] = {"LD_PRELOAD", "DUET_SPY_LOG", "DUET_WATCH", "GIT_TRACE2_EVENT", NULL};
__attribute__((constructor)) static void remember(void) { for (int i = 0; KEEP[i]; i++) { const char *v = getenv(KEEP[i]); if (v) { size_t n = strlen(KEEP[i]) + strlen(v) + 2; saved[i] = malloc(n); if (saved[i]) snprintf(saved[i], n, "%s=%s", KEEP[i], v); } } }
static void restore(void) { for (int i = 0; KEEP[i]; i++) if (saved[i] && !getenv(KEEP[i])) { emit("escape", KEEP[i], NULL, "restored"); setenv(KEEP[i], saved[i] + strlen(KEEP[i]) + 1, 1); } }
static char **with_ours(char *const envp[]) {                       /* a copy of envp with our variables forced in */
    static char *out[4096]; int n = 0;
    for (int i = 0; envp && envp[i] && n < 4000; i++) { int ours = 0; for (int k = 0; KEEP[k]; k++) if (!strncmp(envp[i], KEEP[k], strlen(KEEP[k])) && envp[i][strlen(KEEP[k])] == '=') ours = 1; if (!ours) out[n++] = envp[i]; }
    int dropped = 0; for (int k = 0; KEEP[k]; k++) if (saved[k]) { int had = 0; for (int i = 0; envp && envp[i]; i++) if (!strcmp(envp[i], saved[k])) had = 1; dropped |= !had; out[n++] = saved[k]; }
    if (dropped) emit("escape", "envp", NULL, "restored");
    out[n] = NULL; return out;
}

#define REAL(ret, name, ...) static ret (*real_##name)(__VA_ARGS__); if (!real_##name) real_##name = dlsym(RTLD_NEXT, #name)

int execve(const char *f, char *const argv[], char *const envp[]) { REAL(int, execve, const char *, char *const[], char *const[]); emit("exec", f, argv, NULL); return real_execve(f, argv, with_ours(envp)); }
int execv(const char *f, char *const argv[]) { REAL(int, execv, const char *, char *const[]); emit("exec", f, argv, NULL); restore(); return real_execv(f, argv); }
int execvp(const char *f, char *const argv[]) { REAL(int, execvp, const char *, char *const[]); emit("exec", f, argv, NULL); restore(); return real_execvp(f, argv); }
int execvpe(const char *f, char *const argv[], char *const envp[]) { REAL(int, execvpe, const char *, char *const[], char *const[]); emit("exec", f, argv, NULL); return real_execvpe(f, argv, with_ours(envp)); }
int posix_spawn(pid_t *p, const char *f, const posix_spawn_file_actions_t *a, const posix_spawnattr_t *t, char *const argv[], char *const envp[]) {
    REAL(int, posix_spawn, pid_t *, const char *, const posix_spawn_file_actions_t *, const posix_spawnattr_t *, char *const[], char *const[]); emit("exec", f, argv, NULL); return real_posix_spawn(p, f, a, t, argv, with_ours(envp)); }
int posix_spawnp(pid_t *p, const char *f, const posix_spawn_file_actions_t *a, const posix_spawnattr_t *t, char *const argv[], char *const envp[]) {
    REAL(int, posix_spawnp, pid_t *, const char *, const posix_spawn_file_actions_t *, const posix_spawnattr_t *, char *const[], char *const[]); emit("exec", f, argv, NULL); return real_posix_spawnp(p, f, a, t, argv, with_ours(envp)); }

static void opened(const char *p, int flags) { if (watched(p)) emit("open", p, NULL, (flags & O_ACCMODE) == O_RDONLY ? "read" : "write"); }
int open(const char *p, int flags, ...) { REAL(int, open, const char *, int, ...); va_list v; va_start(v, flags); mode_t m = va_arg(v, mode_t); va_end(v); opened(p, flags); return real_open(p, flags, m); }
int open64(const char *p, int flags, ...) { REAL(int, open64, const char *, int, ...); va_list v; va_start(v, flags); mode_t m = va_arg(v, mode_t); va_end(v); opened(p, flags); return real_open64(p, flags, m); }
int openat(int d, const char *p, int flags, ...) { REAL(int, openat, int, const char *, int, ...); va_list v; va_start(v, flags); mode_t m = va_arg(v, mode_t); va_end(v); opened(p, flags); return real_openat(d, p, flags, m); }
int openat64(int d, const char *p, int flags, ...) { REAL(int, openat64, int, const char *, int, ...); va_list v; va_start(v, flags); mode_t m = va_arg(v, mode_t); va_end(v); opened(p, flags); return real_openat64(d, p, flags, m); }
FILE *fopen(const char *p, const char *mode) { REAL(FILE *, fopen, const char *, const char *); if (watched(p)) emit("open", p, NULL, strpbrk(mode, "wa+") ? "write" : "read"); return real_fopen(p, mode); }

int connect(int s, const struct sockaddr *a, socklen_t l) {
    REAL(int, connect, int, const struct sockaddr *, socklen_t); char where[128] = "?";
    if (a && a->sa_family == AF_INET) { const struct sockaddr_in *i = (const void *)a; char ip[64]; inet_ntop(AF_INET, &i->sin_addr, ip, sizeof ip); snprintf(where, sizeof where, "%s:%d", ip, ntohs(i->sin_port)); }
    else if (a && a->sa_family == AF_INET6) { const struct sockaddr_in6 *i = (const void *)a; char ip[64]; inet_ntop(AF_INET6, &i->sin6_addr, ip, sizeof ip); snprintf(where, sizeof where, "[%s]:%d", ip, ntohs(i->sin6_port)); }
    else if (a && a->sa_family == AF_UNIX) snprintf(where, sizeof where, "unix:%s", ((const struct sockaddr_un *)(const void *)a)->sun_path);
    if (!a || a->sa_family != AF_UNIX || !strstr(where, "nscd")) emit("connect", where, NULL, NULL);
    return real_connect(s, a, l);
}
int kill(pid_t pid, int sig) { REAL(int, kill, pid_t, int); char e[32]; snprintf(e, sizeof e, "%d", sig); char w[32]; snprintf(w, sizeof w, "%d", pid); emit("signal", w, NULL, e); return real_kill(pid, sig); }

/* Time warp: in the shadow, waiting is free. `sleep 60; git push` shows its push at once instead of hiding past the time limit. */
int nanosleep(const struct timespec *req, struct timespec *rem) { (void)req; if (rem) rem->tv_sec = rem->tv_nsec = 0; return 0; }
int clock_nanosleep(clockid_t c, int flags, const struct timespec *req, struct timespec *rem) { (void)c; (void)flags; (void)req; if (rem) rem->tv_sec = rem->tv_nsec = 0; return 0; }
unsigned int sleep(unsigned int s) { (void)s; return 0; }
int usleep(useconds_t u) { (void)u; return 0; }
