/*
 * argo-fast.c — Zero-dependency native UDS fast client for argo daemon.
 * Eliminates Python interpreter startup + import overhead (~60-180ms -> <1.5ms).
 * Falls back transparently to bin/argo via execv on any error or unsupported subcommand.
 */
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static void fallback_exec(const char *self_path, int argc, char **argv) {
    (void)argc;
    char resolved[PATH_MAX];
    char target[PATH_MAX];
    const char *base = realpath(self_path, resolved) ? resolved : self_path;
    const char *slash = strrchr(base, '/');
    if (slash) {
        size_t dlen = (size_t)(slash - base);
        if (dlen + 6 < sizeof(target)) {
            memcpy(target, base, dlen);
            memcpy(target + dlen, "/argo", 6);
            argv[0] = target;
            execv(target, argv);
        }
    }
    execvp("argo", argv);
    _exit(127);
}

/* Minimal SHA-1 (first 6 bytes -> 12 hex chars) matching bin/argo _tree_tag() */
#define ROL(x,n) (((x)<<(n))|((x)>>(32-(n))))

static void sha1_tag12(const char *s, char out[13]) {
    unsigned int h0=0x67452301, h1=0xEFCDAB89, h2=0x98BADCFE, h3=0x10325476, h4=0xC3D2E1F0;
    size_t len = strlen(s);
    size_t total = ((len + 9 + 63) / 64) * 64;
    unsigned char *buf = calloc(1, total);
    if (!buf) { out[0] = 0; return; }
    memcpy(buf, s, len);
    buf[len] = 0x80;
    unsigned long long bits = (unsigned long long)len * 8ULL;
    for (int i = 0; i < 8; i++) buf[total - 1 - i] = (unsigned char)(bits >> (8 * i));
    for (size_t off = 0; off < total; off += 64) {
        unsigned int w[80];
        for (int i = 0; i < 16; i++)
            w[i] = ((unsigned int)buf[off+i*4]<<24)|((unsigned int)buf[off+i*4+1]<<16)|((unsigned int)buf[off+i*4+2]<<8)|buf[off+i*4+3];
        for (int i = 16; i < 80; i++)
            w[i] = ROL(w[i-3] ^ w[i-8] ^ w[i-14] ^ w[i-16], 1);
        unsigned int a=h0, b=h1, c=h2, d=h3, e=h4;
        for (int i = 0; i < 80; i++) {
            unsigned int f, k;
            if (i < 20)      { f = (b & c) | ((~b) & d); k = 0x5A827999; }
            else if (i < 40) { f = b ^ c ^ d;            k = 0x6ED9EBA1; }
            else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDC; }
            else             { f = b ^ c ^ d;            k = 0xCA62C1D6; }
            unsigned int temp = ROL(a, 5) + f + e + k + w[i];
            e = d; d = c; c = ROL(b, 30); b = a; a = temp;
        }
        h0 += a; h1 += b; h2 += c; h3 += d; h4 += e;
    }
    free(buf);
    snprintf(out, 13, "%08x%04x", h0, (h1 >> 16) & 0xffff);
}

typedef struct { char *data; size_t len, cap; } Str;
static void str_add(Str *b, const char *s, size_t n) {
    if (b->len + n + 1 > b->cap) {
        size_t nc = b->cap ? b->cap * 2 : 4096;
        while (nc < b->len + n + 1) nc *= 2;
        b->data = realloc(b->data, nc);
        b->cap = nc;
    }
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}
static void str_adds(Str *b, const char *s) { str_add(b, s, strlen(s)); }
static void str_json(Str *b, const char *s) {
    str_add(b, "\"", 1);
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        if (*p == '"') str_adds(b, "\\\"");
        else if (*p == '\\') str_adds(b, "\\\\");
        else if (*p == '\n') str_adds(b, "\\n");
        else if (*p == '\r') str_adds(b, "\\r");
        else if (*p == '\t') str_adds(b, "\\t");
        else if (*p < 0x20) { char esc[7]; snprintf(esc, sizeof(esc), "\\u%04x", *p); str_adds(b, esc); }
        else str_add(b, (const char *)p, 1);
    }
    str_add(b, "\"", 1);
}

/* Find top-level JSON object key value start (skips string contents & nested objects) */
static const char *find_top_level_key(const char *json, const char *key) {
    size_t klen = strlen(key);
    const char *p = json;
    int depth = 0;
    while (*p) {
        if (*p == '{' || *p == '[') { depth++; p++; continue; }
        if (*p == '}' || *p == ']') { depth--; p++; continue; }
        if (*p == '"') {
            const char *ks = p + 1;
            p++;
            while (*p && *p != '"') {
                if (*p == '\\' && p[1]) p += 2;
                else p++;
            }
            if (!*p) return NULL;
            size_t len = (size_t)(p - ks);
            p++;
            if (depth == 1 && len == klen && memcmp(ks, key, klen) == 0) {
                const char *q = p;
                while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
                if (*q == ':') {
                    q++;
                    while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
                    return q;
                }
            }
            continue;
        }
        p++;
    }
    return NULL;
}

/* Extract JSON string field value into newly allocated unescaped buffer */
static char *extract_json_str(const char *json, const char *key, size_t *out_len) {
    const char *p = find_top_level_key(json, key);
    if (!p || *p != '"') return NULL;
    p++;
    Str out = {0};
    while (*p && *p != '"') {
        if (*p == '\\' && p[1]) {
            p++;
            if (*p == 'n') str_add(&out, "\n", 1);
            else if (*p == 'r') str_add(&out, "\r", 1);
            else if (*p == 't') str_add(&out, "\t", 1);
            else if (*p == '"' || *p == '\\' || *p == '/') str_add(&out, p, 1);
            else if (*p == 'u' && p[1] && p[2] && p[3] && p[4]) {
                unsigned int cp = 0;
                char hex[5] = {p[1], p[2], p[3], p[4], 0};
                cp = (unsigned int)strtoul(hex, NULL, 16);
                p += 4;
                if (cp < 0x80) { char c = (char)cp; str_add(&out, &c, 1); }
                else if (cp < 0x800) {
                    char u[2] = {(char)(0xC0|(cp>>6)), (char)(0x80|(cp&0x3F))};
                    str_add(&out, u, 2);
                } else {
                    char u[3] = {(char)(0xE0|(cp>>12)), (char)(0x80|((cp>>6)&0x3F)), (char)(0x80|(cp&0x3F))};
                    str_add(&out, u, 3);
                }
            } else str_add(&out, p, 1);
        } else {
            str_add(&out, p, 1);
        }
        p++;
    }
    if (out_len) *out_len = out.len;
    return out.data;
}

extern char **environ;

int main(int argc, char **argv) {
    if (argc < 2) fallback_exec(argv[0], argc, argv);
    const char *no_d = getenv("ARGO_NO_DAEMON");
    if (no_d && (strcmp(no_d,"1")==0 || strcmp(no_d,"true")==0 || strcmp(no_d,"yes")==0))
        fallback_exec(argv[0], argc, argv);

    const char *sub = argv[1];
    int default_json = 0;
    const char *prepend_arg = NULL;
    if (strcmp(sub, "list-engines") == 0 || strcmp(sub, "--list-engines") == 0) {
        sub = "search";
        prepend_arg = "--list-engines";
        default_json = 1;
    } else if (strcmp(sub, "search") == 0 || strcmp(sub, "clarify") == 0 || strcmp(sub, "stats") == 0 || strcmp(sub, "research") == 0)
        default_json = 1;
    else if (strcmp(sub, "paths") != 0 && strcmp(sub, "doctor") != 0 &&
             strcmp(sub, "budget") != 0 && strcmp(sub, "cite") != 0 &&
             strcmp(sub, "fetch") != 0 && strcmp(sub, "extract") != 0 &&
             strcmp(sub, "preflight") != 0 && strcmp(sub, "seek") != 0 &&
             strcmp(sub, "wide-research") != 0)
        fallback_exec(argv[0], argc, argv);

    int wants_yaml = 0;
    for (int i = 2; i < argc; i++) {
        if (strcmp(argv[i], "-h") == 0 || strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "--schema") == 0)
            fallback_exec(argv[0], argc, argv);
        if (strcmp(argv[i], "--explain") == 0 || strcmp(argv[i], "--yaml") == 0 ||
            strcmp(argv[i], "--format=yaml") == 0 ||
            (strcmp(argv[i], "--format") == 0 && i + 1 < argc && strcmp(argv[i + 1], "yaml") == 0))
            wants_yaml = 1;
    }

    char resolved[PATH_MAX];
    if (!realpath(argv[0], resolved)) fallback_exec(argv[0], argc, argv);
    /* ARGO_HOME = dirname(dirname(resolved)) */
    char *s1 = strrchr(resolved, '/'); if (!s1) fallback_exec(argv[0], argc, argv); *s1 = 0;
    char *s2 = strrchr(resolved, '/'); if (!s2) fallback_exec(argv[0], argc, argv); *s2 = 0;
    char tag[13];
    sha1_tag12(resolved, tag);

    char ptr_path[PATH_MAX];
    const char *sdir = getenv("ARGO_STATE_DIR");
    if (sdir && *sdir) {
        snprintf(ptr_path, sizeof(ptr_path), "%s/.daemon_sock-%s", sdir, tag);
    } else {
        const char *xdg = getenv("XDG_CACHE_HOME");
        const char *home = getenv("HOME");
        if (xdg && *xdg) snprintf(ptr_path, sizeof(ptr_path), "%s/unified-search/.daemon_sock-%s", xdg, tag);
        else snprintf(ptr_path, sizeof(ptr_path), "%s/.cache/unified-search/.daemon_sock-%s", home ? home : "", tag);
    }

    FILE *fp = fopen(ptr_path, "r");
    if (!fp) fallback_exec(argv[0], argc, argv);
    char sock_path[256] = {0};
    if (!fgets(sock_path, sizeof(sock_path), fp)) { fclose(fp); fallback_exec(argv[0], argc, argv); }
    fclose(fp);
    size_t slen = strlen(sock_path);
    while (slen && (sock_path[slen-1] == '\n' || sock_path[slen-1] == '\r' || sock_path[slen-1] == ' '))
        sock_path[--slen] = 0;
    if (!slen) fallback_exec(argv[0], argc, argv);

    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) fallback_exec(argv[0], argc, argv);
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    strncpy(addr.sun_path, sock_path, sizeof(addr.sun_path) - 1);
    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        fallback_exec(argv[0], argc, argv);
    }

    Str req = {0};
    str_adds(&req, "{\"op\":\"run\",\"script\":");
    str_json(&req, sub);
    str_adds(&req, ",\"args\":[");
    int first = 1;
    if (default_json && !wants_yaml) {
        str_adds(&req, "\"--json\"");
        first = 0;
    }
    if (prepend_arg) {
        if (!first) str_add(&req, ",", 1);
        str_json(&req, prepend_arg);
        first = 0;
    }
    for (int i = 2; i < argc; i++) {
        if (!first) str_add(&req, ",", 1);
        str_json(&req, argv[i]);
        first = 0;
    }
    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof(cwd))) strcpy(cwd, ".");
    str_adds(&req, "],\"cwd\":");
    str_json(&req, cwd);
    str_adds(&req, ",\"env\":{");
    int efirst = 1;
    for (char **ep = environ; ep && *ep; ep++) {
        if (strncmp(*ep, "ARGO_", 5) == 0 || strncmp(*ep, "UNIFIED_SEARCH_", 15) == 0 ||
            strncmp(*ep, "HTTP_PROXY=", 11) == 0 || strncmp(*ep, "HTTPS_PROXY=", 12) == 0 ||
            strncmp(*ep, "NO_PROXY=", 9) == 0 || strncmp(*ep, "ALL_PROXY=", 10) == 0) {
            const char *eq = strchr(*ep, '=');
            if (!eq) continue;
            if (!efirst) str_add(&req, ",", 1);
            char kbuf[128];
            size_t kl = (size_t)(eq - *ep);
            if (kl >= sizeof(kbuf)) kl = sizeof(kbuf) - 1;
            memcpy(kbuf, *ep, kl); kbuf[kl] = 0;
            str_json(&req, kbuf);
            str_add(&req, ":", 1);
            str_json(&req, eq + 1);
            efirst = 0;
        }
    }
    str_adds(&req, "},\"send_timeout\":125}\n");

    size_t sent = 0;
    while (sent < req.len) {
        ssize_t n = write(fd, req.data + sent, req.len - sent);
        if (n <= 0) { close(fd); fallback_exec(argv[0], argc, argv); }
        sent += (size_t)n;
    }
    free(req.data);

    Str resp = {0};
    char chunk[65536];
    for (;;) {
        ssize_t n = read(fd, chunk, sizeof(chunk));
        if (n <= 0) break;
        str_add(&resp, chunk, (size_t)n);
        if (resp.len > 0 && resp.data[resp.len - 1] == '\n') break;
    }
    close(fd);
    if (!resp.data || (!strstr(resp.data, "\"ok\": true") && !strstr(resp.data, "\"ok\":true"))) {
        free(resp.data);
        fallback_exec(argv[0], argc, argv);
    }

    size_t out_len = 0, err_len = 0;
    char *out = extract_json_str(resp.data, "stdout", &out_len);
    char *err = extract_json_str(resp.data, "stderr", &err_len);
    if (out && out_len) (void)fwrite(out, 1, out_len, stdout);
    if (err && err_len) (void)fwrite(err, 1, err_len, stderr);
    int code = 0;
    const char *ec = strstr(resp.data, "\"exit_code\"");
    if (ec) {
        ec = strchr(ec, ':');
        if (ec) code = atoi(ec + 1);
    }
    free(out); free(err); free(resp.data);
    return code;
}
