/* SPDX-License-Identifier: BSD-2-Clause */
/* sysctl(8) for XNU/wasm: sysctl [-n] [-a] [name[=value] ...] */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

int sysctl(int *, unsigned, void *, size_t *, void *, size_t);
#define CTL_MAXNAME 12
#define CTLTYPE 0xf
#define CTLTYPE_NODE 1
#define CTLTYPE_INT 2
#define CTLTYPE_STRING 3
#define CTLTYPE_QUAD 4
#define CTLTYPE_OPAQUE 5

static int nflag;

static int name2oid(const char *name, int *oid, size_t *len)
{
	int mib[2] = { 0, 3 };
	*len = CTL_MAXNAME * sizeof(int);
	if (sysctl(mib, 2, oid, len, (void *)name, strlen(name)) < 0) return -1;
	*len /= sizeof(int);
	return 0;
}

static int oidfmt(const int *oid, size_t len, unsigned *kind, char *fmt, size_t fmtlen)
{
	int mib[CTL_MAXNAME + 2] = { 0, 4 };
	char buf[256];
	size_t j = sizeof buf;
	memcpy(mib + 2, oid, len * sizeof(int));
	if (sysctl(mib, len + 2, buf, &j, 0, 0) < 0) return -1;
	if (j <= sizeof *kind || j > sizeof buf || !memchr(buf + sizeof *kind, 0, j - sizeof *kind))
		return -1;
	memcpy(kind, buf, sizeof *kind);
	snprintf(fmt, fmtlen, "%s", buf + sizeof *kind);
	return 0;
}

static int oid2name(const int *oid, size_t len, char *name, size_t namelen)
{
	int mib[CTL_MAXNAME + 2] = { 0, 1 };
	memcpy(mib + 2, oid, len * sizeof(int));
	return sysctl(mib, len + 2, name, &namelen, 0, 0);
}

static void show(const char *name, int *oid, size_t len)
{
	unsigned kind;
	char fmt[64];
	unsigned char *val;
	size_t vlen = 0;

	if (oidfmt(oid, len, &kind, fmt, sizeof fmt) < 0) return;
	if ((kind & CTLTYPE) == CTLTYPE_NODE) return;
	if (sysctl(oid, len, 0, &vlen, 0, 0) < 0 || vlen > SIZE_MAX - 16) return;
	val = calloc(1, vlen + 16);
	if (!val) return;
	vlen += 16;
	if (sysctl(oid, len, val, &vlen, 0, 0) < 0) { free(val); return; }
	if (!nflag) printf("%s: ", name);
	switch (kind & CTLTYPE) {
	case CTLTYPE_STRING:
		printf("%.*s\n", (int)vlen, (char *)val);
		break;
	case CTLTYPE_INT:
		for (size_t i = 0; i + 4 <= vlen; i += 4) {
			if (i) putchar(' ');
			if (fmt[1] == 'U') printf("%u", *(unsigned *)(val + i));
			else printf("%d", *(int *)(val + i));
		}
		putchar('\n');
		break;
	case CTLTYPE_QUAD:
		if (fmt[1] == 'U') printf("%llu\n", *(unsigned long long *)val);
		else printf("%lld\n", *(long long *)val);
		break;
	default:
		if (!strcmp(fmt, "S,timeval")) {
			long long sec = *(long long *)val;
			int usec = *(int *)(val + 8);
			time_t t = sec;
			char tb[64];
			strftime(tb, sizeof tb, "%a %b %e %H:%M:%S %Y", localtime(&t));
			printf("{ sec = %lld, usec = %d } %s\n", sec, usec, tb);
		} else if (fmt[0] == 'L' || fmt[0] == 'Q') {
			printf("%lld\n", *(long long *)val);
		} else if (fmt[0] == 'I') {
			printf("%d\n", *(int *)val);
		} else {
			printf("Format:%s Length:%zu Dump:0x", fmt, vlen);
			for (size_t i = 0; i < vlen && i < 16; i++) printf("%02x", val[i]);
			printf("...\n");
		}
	}
	free(val);
}

static void walk(const char *prefix)
{
	int mib[CTL_MAXNAME + 2] = { 0, 2 }, next[CTL_MAXNAME];
	int cur[CTL_MAXNAME];
	size_t clen = 0, nlen;
	char name[256];

	if (prefix) {
		if (name2oid(prefix, cur, &clen) < 0) return;
	} else {
		cur[0] = 1; clen = 1;
	}
	int base[CTL_MAXNAME]; size_t blen = clen;
	memcpy(base, cur, clen * sizeof(int));
	/* the node itself first, if it is a leaf */
	if (prefix) {
		unsigned kind; char fmt[64];
		if (oidfmt(cur, clen, &kind, fmt, sizeof fmt) == 0 && (kind & CTLTYPE) != CTLTYPE_NODE) {
			show(prefix, cur, clen);
			return;
		}
	}
	for (;;) {
		memcpy(mib + 2, cur, clen * sizeof(int));
		nlen = sizeof next;
		if (sysctl(mib, clen + 2, next, &nlen, 0, 0) < 0) return;
		nlen /= sizeof(int);
		if (prefix && (nlen < blen || memcmp(next, base, blen * sizeof(int)))) return;
		memcpy(cur, next, nlen * sizeof(int));
		clen = nlen;
		if (oid2name(cur, clen, name, sizeof name) == 0) show(name, cur, clen);
	}
}

int main(int argc, char **argv)
{
	int i, all = 0, rc = 0;

	for (i = 1; i < argc && argv[i][0] == '-'; i++) {
		for (char *p = argv[i] + 1; *p; p++) {
			if (*p == 'n') nflag = 1;
			else if (*p == 'a' || *p == 'A' || *p == 'X') all = 1;
			else if (*p == 'h' || *p == 'e' || *p == 'b') ;
			else { fprintf(stderr, "usage: sysctl [-n] [-a] [name[=value] ...]\n"); return 2; }
		}
	}
	if (all || i == argc) { walk(0); return 0; }
	for (; i < argc; i++) {
		char *name = argv[i], *eq = strchr(name, '=');
		int oid[CTL_MAXNAME];
		size_t len;
		if (eq) *eq++ = 0;
		if (name2oid(name, oid, &len) < 0) {
			fprintf(stderr, "sysctl: unknown oid '%s'\n", name);
			rc = 1;
			continue;
		}
		if (eq) {
			unsigned kind; char fmt[64];
			if (oidfmt(oid, len, &kind, fmt, sizeof fmt) < 0) {
				fprintf(stderr, "sysctl: cannot get format for '%s'\n", name);
				rc = 1;
				continue;
			}
			if ((kind & CTLTYPE) == CTLTYPE_STRING) {
				if (sysctl(oid, len, 0, 0, eq, strlen(eq)) < 0) { perror(name); rc = 1; continue; }
			} else if ((kind & CTLTYPE) == CTLTYPE_QUAD) {
				long long v = strtoll(eq, 0, 0);
				if (sysctl(oid, len, 0, 0, &v, sizeof v) < 0) { perror(name); rc = 1; continue; }
			} else {
				int v = strtol(eq, 0, 0);
				if (sysctl(oid, len, 0, 0, &v, sizeof v) < 0) { perror(name); rc = 1; continue; }
			}
		}
		walk(name);
	}
	return rc;
}
