#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include "Cipher.h"

struct md5_context;
void md5_starts(md5_context*) {}
void md5_update(md5_context*, unsigned char*, int) {}
void md5_finish(md5_context*, unsigned char*) {}

static bool read_all(void* buf, size_t n) {
    unsigned char* p = (unsigned char*)buf;
    size_t got = 0;
    while (got < n) {
        ssize_t r = read(STDIN_FILENO, p + got, n - got);
        if (r <= 0) return false;
        got += (size_t)r;
    }
    return true;
}

static bool write_all(const void* buf, size_t n) {
    const unsigned char* p = (const unsigned char*)buf;
    size_t sent = 0;
    while (sent < n) {
        ssize_t w = write(STDOUT_FILENO, p + sent, n - sent);
        if (w <= 0) return false;
        sent += (size_t)w;
    }
    return true;
}

int main() {
    Cipher cipher;
    unsigned char inbuf[131072];
    unsigned char outbuf[131072];

    for (;;) {
        unsigned char hdr[7];
        if (!read_all(hdr, 7)) break;
        unsigned char op = hdr[0];
        unsigned short pkt_id = (unsigned short)(hdr[1] | (hdr[2] << 8));
        unsigned int len = (unsigned int)(hdr[3] | (hdr[4] << 8) | (hdr[5] << 16) | (hdr[6] << 24));
        if (len > sizeof(inbuf)) {
            unsigned char rep[5] = {0, 0, 0, 0, 0};
            write_all(rep, 5);
            break;
        }
        if (len > 0 && !read_all(inbuf, len)) break;

        unsigned char ok = 0;
        int outlen = 0;
        if (op == 0) {
            ok = cipher.Initialize(inbuf, (int)len) ? 1 : 0;
            outlen = 0;
        } else if (op == 1) {
            int adj = (int)len;
            cipher.AdjustDataSize((int)pkt_id, &adj);
            if (adj > (int)len) memset(inbuf + len, 0, (size_t)(adj - (int)len));
            outlen = sizeof(outbuf);
            ok = cipher.Encrypt((int)pkt_id, inbuf, adj, outbuf, &outlen) ? 1 : 0;
            if (!ok) outlen = 0;
        } else if (op == 2) {
            outlen = sizeof(outbuf);
            ok = cipher.Decrypt((int)pkt_id, inbuf, (int)len, outbuf, &outlen) ? 1 : 0;
            if (!ok) outlen = 0;
        } else if (op == 3) {
            int adj = (int)len;
            cipher.AdjustDataSize((int)pkt_id, &adj);
            ok = 1;
            outlen = 4;
            memcpy(outbuf, &adj, 4);
        }

        unsigned char rep[5];
        rep[0] = ok;
        rep[1] = (unsigned char)(outlen & 0xFF);
        rep[2] = (unsigned char)((outlen >> 8) & 0xFF);
        rep[3] = (unsigned char)((outlen >> 16) & 0xFF);
        rep[4] = (unsigned char)((outlen >> 24) & 0xFF);
        if (!write_all(rep, 5)) break;
        if (outlen > 0 && !write_all(outbuf, (size_t)outlen)) break;
    }
    return 0;
}
