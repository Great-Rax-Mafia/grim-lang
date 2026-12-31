"""The C runtime embedded at the top of every generated translation unit."""

RUNTIME_C = r"""/* ---- GrimLang runtime ---- */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t  grim_bool;
typedef uint32_t grim_char;

#define true 1
#define false 0

typedef int8_t   i8;
typedef int16_t  i16;
typedef int32_t  i32;
typedef int64_t  i64;
typedef uint8_t  u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef float    f32;
typedef double   f64;

#if defined(__FLT16_MANT_DIG__)
typedef _Float16 f16;
#else
typedef float f16;
#endif

/* A GrimLang string: UTF-32 code points, length and capacity exclude the
   trailing NUL code point. data may be NULL when the string is empty. */
typedef struct string {
    grim_char* data;
    u64 len;
    u64 cap;
} string;

/* Every string buffer is tracked by the runtime so the generated C can
   release anything the user did not free explicitly when the program exits.
   The data pointer stored in a string points at block->data. */
typedef struct grim_string_block {
    struct grim_string_block* next;
    grim_char data[];
} grim_string_block;

static grim_string_block* grim_string_blocks = NULL;

static void grim_oom(void) {
    fputs("grim: out of memory\n", stderr);
    abort();
}

static grim_string_block* grim_string_block_new(u64 cap) {
    if (cap == 0) cap = 1;
    grim_string_block* block = (grim_string_block*)malloc(
        sizeof(grim_string_block) + cap * sizeof(grim_char));
    if (!block) grim_oom();
    block->next = grim_string_blocks;
    grim_string_blocks = block;
    return block;
}

static grim_bool grim_string_block_is_managed(void* data) {
    if (!data) return false;
    for (grim_string_block* block = grim_string_blocks; block; block = block->next) {
        if ((void*)block->data == data) return true;
    }
    return false;
}

static grim_bool grim_string_block_release(void* data) {
    if (!data) return false;
    grim_string_block** link = &grim_string_blocks;
    while (*link) {
        grim_string_block* block = *link;
        if ((void*)block->data == data) {
            *link = block->next;
            free(block);
            return true;
        }
        link = &block->next;
    }
    return false;
}

static void grim_string_cleanup(void) {
    grim_string_block* block = grim_string_blocks;
    grim_string_blocks = NULL;
    while (block) {
        grim_string_block* next = block->next;
        free(block);
        block = next;
    }
}

static void* grim_alloc(u64 bytes) {
    void* p = calloc(1, bytes ? (size_t)bytes : 1);
    if (!p) grim_oom();
    return p;
}

static void* grim_malloc_raw(u64 bytes) {
    void* p = malloc(bytes ? (size_t)bytes : 1);
    if (!p) grim_oom();
    return p;
}

static void* grim_reallocate(void* p, u64 bytes) {
    if (grim_string_block_is_managed(p)) {
        fputs("grim: cannot realloc a managed string buffer\n", stderr);
        abort();
    }
    void* q = realloc(p, bytes ? (size_t)bytes : 1);
    if (!q) grim_oom();
    return q;
}

static void grim_free(void* p) {
    if (grim_string_block_is_managed(p)) {
        fputs("grim: string buffers are managed and freed at exit\n", stderr);
        abort();
    }
    free(p);
}

static void grim_memcpy(void* dst, void* src, u64 n) {
    if (n) memcpy(dst, src, (size_t)n);
}

/* ---- UTF-8 <-> UTF-32 helpers ---- */

static u32 grim_utf8_decode(const unsigned char** pp) {
    const unsigned char* s = *pp;
    u32 cp;
    int extra;
    if (s[0] < 0x80) {
        *pp = s + 1;
        return s[0];
    } else if ((s[0] & 0xE0) == 0xC0) {
        cp = s[0] & 0x1F; extra = 1;
    } else if ((s[0] & 0xF0) == 0xE0) {
        cp = s[0] & 0x0F; extra = 2;
    } else if ((s[0] & 0xF8) == 0xF0) {
        cp = s[0] & 0x07; extra = 3;
    } else {
        *pp = s + 1;
        return 0xFFFD;
    }
    for (int i = 1; i <= extra; i++) {
        if ((s[i] & 0xC0) != 0x80) {
            *pp = s + i;
            return 0xFFFD;
        }
        cp = (cp << 6) | (u32)(s[i] & 0x3F);
    }
    *pp = s + extra + 1;
    return cp;
}

static void grim_utf8_write(u32 cp, FILE* out) {
    char buf[4];
    size_t n;
    if (cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) cp = 0xFFFD;
    if (cp < 0x80) {
        buf[0] = (char)cp; n = 1;
    } else if (cp < 0x800) {
        buf[0] = (char)(0xC0 | (cp >> 6));
        buf[1] = (char)(0x80 | (cp & 0x3F));
        n = 2;
    } else if (cp < 0x10000) {
        buf[0] = (char)(0xE0 | (cp >> 12));
        buf[1] = (char)(0x80 | ((cp >> 6) & 0x3F));
        buf[2] = (char)(0x80 | (cp & 0x3F));
        n = 3;
    } else {
        buf[0] = (char)(0xF0 | (cp >> 18));
        buf[1] = (char)(0x80 | ((cp >> 12) & 0x3F));
        buf[2] = (char)(0x80 | ((cp >> 6) & 0x3F));
        buf[3] = (char)(0x80 | (cp & 0x3F));
        n = 4;
    }
    fwrite(buf, 1, n, out);
}

/* ---- strings ---- */

static string grim_string_clone(string* s);
static void grim_string_free(string* s);

static void grim_string_reserve(string* s, u64 need) {
    if (s->cap >= need + 1) return;
    u64 cap = s->cap ? s->cap : 8;
    while (cap < need + 1) {
        if (cap > ((u64)-1) / 2) { cap = need + 1; break; }
        cap *= 2;
    }
    grim_string_block* block = grim_string_block_new(cap);
    if (s->data) {
        memcpy(block->data, s->data, s->len * sizeof(grim_char));
        /* Do not release the old block: another string value may still alias
           it. The runtime cleans up all remaining blocks at exit. */
    }
    s->data = block->data;
    s->cap = cap;
}

static string grim_string_from_utf8(const char* src) {
    string s = {0};
    if (!src) return s;
    const unsigned char* p = (const unsigned char*)src;
    u64 len = 0;
    while (*p) {
        grim_utf8_decode(&p);
        len++;
    }
    if (len == 0) return s;
    grim_string_block* block = grim_string_block_new(len + 1);
    s.data = block->data;
    s.len = len;
    s.cap = len + 1;
    p = (const unsigned char*)src;
    for (u64 i = 0; i < len; i++)
        s.data[i] = (grim_char)grim_utf8_decode(&p);
    s.data[len] = 0;
    return s;
}

/* Encode a UTF-32 string as UTF-8 for C APIs. The returned buffer is
   malloc-owned and must be released with free(). */
static char* grim_string_to_utf8(string* s) {
    char* out = (char*)malloc((size_t)(s->len * 4 + 1));
    if (!out) return NULL;
    char* p = out;
    for (u64 i = 0; i < s->len; i++) {
        u32 cp = s->data[i];
        if (cp <= 0x7F) {
            *p++ = (char)cp;
        } else if (cp <= 0x7FF) {
            *p++ = (char)(0xC0 | (cp >> 6));
            *p++ = (char)(0x80 | (cp & 0x3F));
        } else if (cp <= 0xFFFF) {
            *p++ = (char)(0xE0 | (cp >> 12));
            *p++ = (char)(0x80 | ((cp >> 6) & 0x3F));
            *p++ = (char)(0x80 | (cp & 0x3F));
        } else if (cp <= 0x10FFFF) {
            *p++ = (char)(0xF0 | (cp >> 18));
            *p++ = (char)(0x80 | ((cp >> 12) & 0x3F));
            *p++ = (char)(0x80 | ((cp >> 6) & 0x3F));
            *p++ = (char)(0x80 | (cp & 0x3F));
        } else {
            *p++ = '?';
        }
    }
    *p = 0;
    return out;
}

/* ---- files ---- */

static u8* grim_string_to_cstr(string s) {
    return (u8*)grim_string_to_utf8(&s);
}

static u8* grim_string_to_cstr_ref(string* s) {
    return (u8*)grim_string_to_utf8(s);
}

static void* grim_file_open(string path, string mode) {
    char* p = grim_string_to_utf8(&path);
    char* m = grim_string_to_utf8(&mode);
    if (!p || !m) {
        free(p);
        free(m);
        return NULL;
    }
    FILE* f = fopen(p, m);
    free(p);
    free(m);
    return (void*)f;
}

static string grim_file_read_all(void* handle) {
    FILE* f = (FILE*)handle;
    if (!f) return grim_string_from_utf8("");
    long start = ftell(f);
    if (start < 0) start = 0;
    if (fseek(f, 0, SEEK_END) != 0) return grim_string_from_utf8("");
    long end = ftell(f);
    if (end < start) end = start;
    if (fseek(f, start, SEEK_SET) != 0) return grim_string_from_utf8("");
    u64 n = (u64)(end - start);
    char* buffer = (char*)malloc((size_t)n + 1);
    if (!buffer) return grim_string_from_utf8("");
    size_t got = fread(buffer, 1, (size_t)n, f);
    buffer[got] = 0;
    string result = grim_string_from_utf8(buffer);
    free(buffer);
    return result;
}

static grim_bool grim_file_write(void* handle, string content) {
    FILE* f = (FILE*)handle;
    if (!f) return false;
    char* buffer = grim_string_to_utf8(&content);
    if (!buffer) return false;
    size_t n = strlen(buffer);
    size_t wrote = fwrite(buffer, 1, n, f);
    free(buffer);
    return wrote == n;
}

static void grim_file_close(void* handle) {
    if (handle) fclose((FILE*)handle);
}

static void grim_string_set(string* dst, string src) {
    if (dst->data == src.data) {
        dst->len = src.len;
        return;
    }
    if (src.len == 0) {
        dst->len = 0;
        if (dst->data) dst->data[0] = 0;
        return;
    }
    grim_string_reserve(dst, src.len);
    memcpy(dst->data, src.data, src.len * sizeof(grim_char));
    dst->len = src.len;
    dst->data[dst->len] = 0;
}

static void grim_string_append(string* dst, string src) {
    if (src.len == 0) return;
    if (dst->data == src.data) {
        string copy = grim_string_clone(dst);
        grim_string_reserve(dst, dst->len + copy.len);
        memcpy(dst->data + dst->len, copy.data, copy.len * sizeof(grim_char));
        dst->len += copy.len;
        dst->data[dst->len] = 0;
        grim_string_free(&copy);
        return;
    }
    grim_string_reserve(dst, dst->len + src.len);
    memcpy(dst->data + dst->len, src.data, src.len * sizeof(grim_char));
    dst->len += src.len;
    dst->data[dst->len] = 0;
}

static void grim_string_clear(string* dst) {
    dst->len = 0;
    if (dst->data) dst->data[0] = 0;
}

static void grim_string_free(string* s) {
    if (!s) return;
    grim_string_block_release(s->data);
    s->data = NULL;
    s->len = 0;
    s->cap = 0;
}

static u64 grim_string_length(string* s) {
    return s ? s->len : 0;
}

static string grim_string_clone(string* s) {
    string r = {0};
    if (!s || s->len == 0) return r;
    grim_string_block* block = grim_string_block_new(s->len + 1);
    r.data = block->data;
    memcpy(r.data, s->data, s->len * sizeof(grim_char));
    r.len = s->len;
    r.cap = s->len + 1;
    r.data[r.len] = 0;
    return r;
}

static string grim_string_substring(string* s, u64 start, u64 len) {
    string out = {0};
    if (!s || start >= s->len || len == 0) return out;
    if (start + len > s->len) len = s->len - start;
    grim_string_block* block = grim_string_block_new(len + 1);
    out.data = block->data;
    out.len = len;
    out.cap = len + 1;
    memcpy(out.data, s->data + start, len * sizeof(grim_char));
    out.data[len] = 0;
    return out;
}

static string grim_string_concat(string a, string b) {
    string r = {0};
    if (a.len + b.len == 0) return r;
    grim_string_block* block = grim_string_block_new(a.len + b.len + 1);
    r.data = block->data;
    if (a.len) memcpy(r.data, a.data, a.len * sizeof(grim_char));
    if (b.len) memcpy(r.data + a.len, b.data, b.len * sizeof(grim_char));
    r.len = a.len + b.len;
    r.cap = r.len + 1;
    r.data[r.len] = 0;
    return r;
}

static grim_bool grim_string_equals(string* a, string b) {
    if (!a || a->len != b.len) return false;
    if (a->len == 0) return true;
    return memcmp(a->data, b.data, a->len * sizeof(grim_char)) == 0;
}

/* ---- output ---- */

static void grim_print_string(string s) {
    for (u64 i = 0; i < s.len; i++)
        grim_utf8_write(s.data[i], stdout);
}

static void grim_print_char(grim_char c) {
    grim_utf8_write(c, stdout);
}

static void grim_print_i64(i64 v) { printf("%lld", (long long)v); }
static void grim_print_u64(u64 v) { printf("%llu", (unsigned long long)v); }
static void grim_print_f64(f64 v) { printf("%g", v); }
static void grim_print_bool(grim_bool v) { fputs(v ? "true" : "false", stdout); }
static void grim_print_ptr(void* p) { printf("%p", p); }

static void grim_println_string(string s) { grim_print_string(s); fputc('\n', stdout); }
static void grim_println_char(grim_char c) { grim_print_char(c); fputc('\n', stdout); }
static void grim_println_i64(i64 v) { grim_print_i64(v); fputc('\n', stdout); }
static void grim_println_u64(u64 v) { grim_print_u64(v); fputc('\n', stdout); }
static void grim_println_f64(f64 v) { grim_print_f64(v); fputc('\n', stdout); }
static void grim_println_bool(grim_bool v) { grim_print_bool(v); fputc('\n', stdout); }
static void grim_println_ptr(void* p) { grim_print_ptr(p); fputc('\n', stdout); }
static void grim_println_empty(void) { fputc('\n', stdout); }

/* ---- end of runtime ---- */
"""
