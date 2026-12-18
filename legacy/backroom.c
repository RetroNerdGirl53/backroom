/*
 * Backroom for machines that run FoxPro, Clipper, or dBase and cannot run
 * Python 3: DOS, a Windows 3.1 DOS session, and Windows 95/98/ME.
 *
 * Build: see BUILD.TXT. The program reads a .DBF and never writes it.
 * Counts go to BACKROOM.LOG beside the shop file.
 */

#include <ctype.h>
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define MAX_ITEMS 8000
#define PAGE 16
#define NAME 260

typedef struct Item {
    char sku[16];
    char desc[80];
    char bin[8];
    char vendor[12];
    double qty;
    double price;
    int has_qty;
    int has_price;
    int recno;
} Item;

typedef struct Shop {
    char name[64];
    char file[16];
    char path[NAME];
    char dir[NAME];
    char sku_col[12];
    char desc_col[12];
    char qty_col[12];
    char price_col[12];
    char bin_col[12];
    char vendor_col[12];
    double low_at;
    int forced;
    int live;
    int deleted;
    int truncated;
} Shop;

static Item g_items[MAX_ITEMS];
static int g_count;
static int g_score[MAX_ITEMS];
static int g_hits[MAX_ITEMS];
static int g_nhits;
static int g_page;
static int g_searching;
static Shop g_shop;

static const char *SKU_NAMES[] = {
    "SKU", "ITEM", "ITEMNO", "ITEM_NO", "PART", "PARTNO", "PART_NO", "STOCK",
    "STOCKNO", "STOCK_NO", "CODE", "PRODUCT", "ITEMNUM", NULL
};
static const char *DESC_NAMES[] = {
    "DESC", "DESCR", "DESCRIPT", "DESCRIPTION", "NAME", "ITEMNAME", "TITLE", NULL
};
static const char *QTY_NAMES[] = {
    "QTY", "ONHAND", "ON_HAND", "QOH", "QUANTITY", "STOCKQTY", "QTYOH", "UNITS", NULL
};
static const char *PRICE_NAMES[] = {
    "PRICE", "RETAIL", "UNITPRICE", "SELL", "LIST", "SELLPRICE", NULL
};
static const char *COST_NAMES[] = {"COST", "UNITCOST", "AVGCOST", NULL};
static const char *BIN_NAMES[] = {"BIN", "LOCATION", "LOC", "AISLE", "SHELF", NULL};
static const char *VENDOR_NAMES[] = {"VENDOR", "SUPPLIER", "VENDNO", "VEND", NULL};

static const char *GROUPS[][4] = {
    {"bolt", "screw", "fastener", NULL},
    {"lag", "lagscrew", NULL},
    {"nut", "washer", NULL},
    {"hose", "tubing", NULL},
    {"paint", "primer", NULL},
    {"nail", "brad", NULL},
    {"wire", "cable", NULL},
    {"pipe", "pvc", "plumbing", NULL},
    {"tape", "adhesive", NULL},
    {"blade", "saw", NULL},
    {"lock", "key", NULL},
    {"battery", "cell", NULL},
    {"sandpaper", "abrasive", NULL},
    {"hinge", "hasp", NULL},
    {NULL}
};

static int icmp(const char *a, const char *b) {
    while (*a && *b) {
        int ca = tolower((unsigned char)*a++);
        int cb = tolower((unsigned char)*b++);
        if (ca != cb) return ca - cb;
    }
    return tolower((unsigned char)*a) - tolower((unsigned char)*b);
}

static int icmpn(const char *a, const char *b, int n) {
    int i;
    for (i = 0; i < n; i++) {
        int ca = tolower((unsigned char)a[i]);
        int cb = tolower((unsigned char)b[i]);
        if (ca != cb || ca == 0) return ca - cb;
    }
    return 0;
}

static int starts(const char *text, const char *prefix) {
    int n = (int)strlen(prefix);
    return icmpn(text, prefix, n) == 0;
}

static void lower_copy(char *dst, const char *src, int cap) {
    int i = 0;
    if (cap < 1) return;
    while (src[i] && i < cap - 1) {
        dst[i] = (char)tolower((unsigned char)src[i]);
        i++;
    }
    dst[i] = 0;
}

static void squash(char *text) {
    char *r = text;
    char *w = text;
    int space = 1;
    while (*r) {
        if (isspace((unsigned char)*r)) {
            if (!space) {
                *w++ = ' ';
                space = 1;
            }
        } else {
            *w++ = *r;
            space = 0;
        }
        r++;
    }
    if (w > text && w[-1] == ' ') w--;
    *w = 0;
}

static char *find_words(char *hay, const char *needle) {
    int n = (int)strlen(needle);
    char *p;
    for (p = hay; *p; p++) {
        int before = (p == hay) || !isalnum((unsigned char)p[-1]);
        if (before && icmpn(p, needle, n) == 0 && !isalnum((unsigned char)p[n])) return p;
    }
    return NULL;
}

static int listed(const char *name, const char **table) {
    int i;
    for (i = 0; table[i]; i++) {
        if (icmp(name, table[i]) == 0) return 1;
    }
    return 0;
}

static void trim_copy(char *dst, const char *src, int cap) {
    const char *end;
    int n;
    while (*src && isspace((unsigned char)*src)) src++;
    end = src + strlen(src);
    while (end > src && isspace((unsigned char)end[-1])) end--;
    n = (int)(end - src);
    if (n > cap - 1) n = cap - 1;
    memcpy(dst, src, (size_t)n);
    dst[n] = 0;
}

static unsigned short ru16(const unsigned char *p) {
    return (unsigned short)(p[0] | (p[1] << 8));
}

static unsigned long ru32(const unsigned char *p) {
    return (unsigned long)p[0] | ((unsigned long)p[1] << 8) | ((unsigned long)p[2] << 16) |
           ((unsigned long)p[3] << 24);
}

static long ri32(const unsigned char *p) {
    unsigned long u = ru32(p);
    if (u & 0x80000000UL) return (long)u - 4294967296L;
    return (long)u;
}

static double ry(const unsigned char *p) {
    unsigned long long u = 0;
    int i;
    for (i = 7; i >= 0; i--) u = (u << 8) | p[i];
    if (u & 0x8000000000000000ULL) {
        return -((double)(~u + 1ULL)) / 10000.0;
    }
    return (double)u / 10000.0;
}

static int join_path(char *dst, int cap, const char *dir, const char *name) {
    int n;
    if (!dir || !dir[0] || strcmp(dir, ".") == 0) {
        n = snprintf(dst, (size_t)cap, "%s", name);
    } else {
        int len = (int)strlen(dir);
        char sep = (dir[len - 1] == '/' || dir[len - 1] == '\\') ? '\0' : '/';
        if (sep) n = snprintf(dst, (size_t)cap, "%s/%s", dir, name);
        else n = snprintf(dst, (size_t)cap, "%s%s", dir, name);
    }
    return n > 0 && n < cap;
}

static int has_suffix(const char *name, const char *suffix) {
    int n = (int)strlen(name);
    int s = (int)strlen(suffix);
    if (n < s) return 0;
    return icmp(name + n - s, suffix) == 0;
}

static int read_file(const char *path, char *buf, int cap) {
    FILE *fp = fopen(path, "rb");
    int n;
    if (!fp) return 0;
    n = (int)fread(buf, 1, (size_t)(cap - 1), fp);
    fclose(fp);
    buf[n] = 0;
    return 1;
}

static int json_value(const char *json, const char *key, char *out, int cap) {
    char pattern[32];
    const char *p;
    int n = 0;
    snprintf(pattern, sizeof pattern, "\"%s\"", key);
    p = json;
    while ((p = strstr(p, pattern)) != NULL) {
        const char *v = p + strlen(pattern);
        while (*v && isspace((unsigned char)*v)) v++;
        if (*v != ':') {
            p += strlen(pattern);
            continue;
        }
        v++;
        while (*v && isspace((unsigned char)*v)) v++;
        if (*v == 'n' && strncmp(v, "null", 4) == 0) return 0;
        if (*v != '"') {
            while (*v && *v != ',' && *v != '}' && *v != '\n' && n < cap - 1) {
                if (!isspace((unsigned char)*v)) out[n++] = *v;
                v++;
            }
            out[n] = 0;
            return n > 0;
        }
        v++;
        while (*v && *v != '"' && n < cap - 1) {
            if (*v == '\\' && v[1]) v++;
            out[n++] = *v++;
        }
        out[n] = 0;
        return 1;
    }
    return 0;
}

static int read_shop_file(const char *dir, char *path, char *buf, int cap) {
    const char *names[] = {"backroom.json", "BACKROOM.JSON", "BACKROOM.JSO", NULL};
    DIR *folder;
    struct dirent *ent;
    int i;
    for (i = 0; names[i]; i++) {
        if (join_path(path, NAME, dir, names[i]) && read_file(path, buf, cap)) return 1;
    }
    folder = opendir(dir);
    if (!folder) return 0;
    while ((ent = readdir(folder)) != NULL) {
        char upper[20];
        int n = 0;
        while (ent->d_name[n] && n < 18) {
            upper[n] = (char)toupper((unsigned char)ent->d_name[n]);
            n++;
        }
        upper[n] = 0;
        if (strncmp(upper, "BACKRO", 6) == 0 && has_suffix(upper, ".JSO") &&
            join_path(path, NAME, dir, ent->d_name) && read_file(path, buf, cap)) {
            closedir(folder);
            return 1;
        }
    }
    closedir(folder);
    return 0;
}

static void load_config(Shop *shop) {
    char path[NAME];
    char buf[8192];
    char value[80];
    strcpy(shop->name, "Shop inventory");
    shop->low_at = 5;
    shop->forced = 0;
    shop->file[0] = 0;
    shop->sku_col[0] = shop->desc_col[0] = shop->qty_col[0] = 0;
    shop->price_col[0] = shop->bin_col[0] = shop->vendor_col[0] = 0;
    buf[0] = 0;
    if (!read_shop_file(shop->dir, path, buf, (int)sizeof buf)) {
        /* BACKROOM.CFG is handled inside read_shop_file when it is the only file. */
    }
    if (buf[0] == '{' || strstr(buf, "\"shop_name\"") || strstr(buf, "\"low_stock_at\"")) {
        if (json_value(buf, "shop_name", value, (int)sizeof value)) trim_copy(shop->name, value, (int)sizeof shop->name);
        if (json_value(buf, "inventory_file", value, (int)sizeof value)) {
            trim_copy(shop->file, value, (int)sizeof shop->file);
            shop->forced = shop->file[0] != 0;
        }
        if (json_value(buf, "low_stock_at", value, (int)sizeof value)) shop->low_at = atof(value);
        if (json_value(buf, "sku", value, (int)sizeof value)) trim_copy(shop->sku_col, value, 12);
        if (json_value(buf, "desc", value, (int)sizeof value)) trim_copy(shop->desc_col, value, 12);
        if (json_value(buf, "qty", value, (int)sizeof value)) trim_copy(shop->qty_col, value, 12);
        if (json_value(buf, "price", value, (int)sizeof value)) trim_copy(shop->price_col, value, 12);
        if (json_value(buf, "bin", value, (int)sizeof value)) trim_copy(shop->bin_col, value, 12);
        if (json_value(buf, "vendor", value, (int)sizeof value)) trim_copy(shop->vendor_col, value, 12);
        return;
    }
    if (join_path(path, NAME, shop->dir, "BACKROOM.CFG") && read_file(path, buf, (int)sizeof buf)) {
        char *line = buf;
        while (line && *line) {
            char *nl = strchr(line, '\n');
            char *eq;
            if (nl) *nl = 0;
            if (line[0] != '#' && (eq = strchr(line, '=')) != NULL) {
                char key[32];
                *eq = 0;
                trim_copy(key, line, (int)sizeof key);
                trim_copy(value, eq + 1, (int)sizeof value);
                if (icmp(key, "shop") == 0) trim_copy(shop->name, value, (int)sizeof shop->name);
                if (icmp(key, "file") == 0) {
                    trim_copy(shop->file, value, (int)sizeof shop->file);
                    shop->forced = shop->file[0] != 0;
                }
                if (icmp(key, "low") == 0) shop->low_at = atof(value);
                if (icmp(key, "sku") == 0) trim_copy(shop->sku_col, value, 12);
                if (icmp(key, "desc") == 0) trim_copy(shop->desc_col, value, 12);
                if (icmp(key, "qty") == 0) trim_copy(shop->qty_col, value, 12);
                if (icmp(key, "price") == 0) trim_copy(shop->price_col, value, 12);
                if (icmp(key, "bin") == 0) trim_copy(shop->bin_col, value, 12);
                if (icmp(key, "vendor") == 0) trim_copy(shop->vendor_col, value, 12);
            }
            line = nl ? nl + 1 : NULL;
        }
    }
}

static int field_score(char names[][12], int nfields) {
    int score = 0;
    int i;
    int sku = 0, desc = 0, qty = 0, price = 0, bin = 0, cost = 0;
    for (i = 0; i < nfields; i++) {
        if (listed(names[i], SKU_NAMES)) sku = 1;
        if (listed(names[i], DESC_NAMES)) desc = 1;
        if (listed(names[i], QTY_NAMES)) qty = 1;
        if (listed(names[i], PRICE_NAMES)) price = 1;
        if (listed(names[i], BIN_NAMES)) bin = 1;
        if (listed(names[i], COST_NAMES)) cost = 1;
    }
    if (sku) score += 4;
    if (desc) score += 3;
    if (qty) score += 4;
    if (price) score += 3;
    if (bin) score += 1;
    if (cost) score += 1;
    return score;
}

static int pick_col(char names[][12], int nfields, const char *forced, const char **aliases, char *dst) {
    int i;
    if (forced && forced[0]) {
        for (i = 0; i < nfields; i++) {
            if (icmp(names[i], forced) == 0) {
                trim_copy(dst, names[i], 12);
                return 1;
            }
        }
        fprintf(stderr, "Column %s is not in the inventory file.\n", forced);
        return 0;
    }
    for (i = 0; i < nfields; i++) {
        if (listed(names[i], aliases)) {
            trim_copy(dst, names[i], 12);
            return 1;
        }
    }
    dst[0] = 0;
    return 1;
}

static int parse_number_text(const char *text, int decimals, double *out) {
    char buf[64];
    char *end;
    trim_copy(buf, text, (int)sizeof buf);
    if (!buf[0] || strcmp(buf, ".") == 0) return 0;
    *out = strtod(buf, &end);
    if (end == buf) return 0;
    (void)decimals;
    return 1;
}

static void take_text(char *dst, int cap, const unsigned char *raw, int length) {
    int n = length;
    while (n > 0 && (raw[n - 1] == ' ' || raw[n - 1] == 0)) n--;
    if (n > cap - 1) n = cap - 1;
    memcpy(dst, raw, (size_t)n);
    dst[n] = 0;
}

static int load_dbf(const char *path) {
    FILE *fp;
    unsigned char header[32];
    unsigned char desc[32];
    unsigned short header_len;
    unsigned short record_len;
    unsigned long count;
    char names[64][12];
    char types[64];
    unsigned char lengths[64];
    unsigned char decimals[64];
    int nfields = 0;
    int sku_i = -1, desc_i = -1, qty_i = -1, price_i = -1, bin_i = -1, vendor_i = -1;
    char sku_name[12], desc_name[12], qty_name[12], price_name[12], bin_name[12], vendor_name[12];
    unsigned long index;
    unsigned char *record;

    fp = fopen(path, "rb");
    if (!fp) {
        fprintf(stderr, "Cannot open %s\n", path);
        return 0;
    }
    if (fread(header, 1, 32, fp) != 32) {
        fprintf(stderr, "%s is too small to be a DBF\n", path);
        fclose(fp);
        return 0;
    }
    count = ru32(header + 4);
    header_len = ru16(header + 8);
    record_len = ru16(header + 10);
    if (header_len < 33 || record_len < 2) {
        fprintf(stderr, "%s is not a usable DBF\n", path);
        fclose(fp);
        return 0;
    }
    while (nfields < 64 && ftell(fp) < (long)header_len) {
        int c = fgetc(fp);
        if (c == 0x0D || c == EOF) break;
        ungetc(c, fp);
        if (fread(desc, 1, 32, fp) != 32) break;
        take_text(names[nfields], 12, desc, 11);
        if (!names[nfields][0]) continue;
        types[nfields] = (char)toupper(desc[11]);
        lengths[nfields] = desc[16];
        decimals[nfields] = desc[17];
        nfields++;
    }
    if (!pick_col(names, nfields, g_shop.sku_col, SKU_NAMES, sku_name) ||
        !pick_col(names, nfields, g_shop.desc_col, DESC_NAMES, desc_name) ||
        !pick_col(names, nfields, g_shop.qty_col, QTY_NAMES, qty_name) ||
        !pick_col(names, nfields, g_shop.price_col, PRICE_NAMES, price_name) ||
        !pick_col(names, nfields, g_shop.bin_col, BIN_NAMES, bin_name) ||
        !pick_col(names, nfields, g_shop.vendor_col, VENDOR_NAMES, vendor_name)) {
        fclose(fp);
        return 0;
    }
    if (!sku_name[0] || !desc_name[0]) {
        fprintf(stderr, "%s needs a stock number column and a description column.\n", g_shop.file);
        fclose(fp);
        return 0;
    }
    {
        int i;
        for (i = 0; i < nfields; i++) {
            if (icmp(names[i], sku_name) == 0) sku_i = i;
            if (icmp(names[i], desc_name) == 0) desc_i = i;
            if (qty_name[0] && icmp(names[i], qty_name) == 0) qty_i = i;
            if (price_name[0] && icmp(names[i], price_name) == 0) price_i = i;
            if (bin_name[0] && icmp(names[i], bin_name) == 0) bin_i = i;
            if (vendor_name[0] && icmp(names[i], vendor_name) == 0) vendor_i = i;
        }
    }
    if (fseek(fp, header_len, SEEK_SET) != 0) {
        fclose(fp);
        return 0;
    }
    record = (unsigned char *)malloc(record_len);
    if (!record) {
        fclose(fp);
        return 0;
    }
    g_count = 0;
    g_shop.deleted = 0;
    g_shop.truncated = 0;
    for (index = 0; index < count; index++) {
        unsigned char *p;
        int f;
        Item *item;
        if (fread(record, 1, record_len, fp) != record_len) {
            g_shop.truncated = 1;
            break;
        }
        if (record[0] == '*') {
            g_shop.deleted++;
            continue;
        }
        if (g_count >= MAX_ITEMS) {
            g_shop.truncated = 1;
            break;
        }
        item = &g_items[g_count];
        memset(item, 0, sizeof *item);
        item->recno = (int)index + 1;
        p = record + 1;
        for (f = 0; f < nfields; f++) {
            char text[128];
            double number = 0;
            int is_num = 0;
            if (types[f] == 'I' && lengths[f] >= 4) {
                number = (double)ri32(p);
                is_num = 1;
                snprintf(text, sizeof text, "%.0f", number);
            } else if (types[f] == 'Y' && lengths[f] >= 8) {
                number = ry(p);
                is_num = 1;
                snprintf(text, sizeof text, "%.4f", number);
            } else if (types[f] == 'B' && lengths[f] >= 8) {
                memcpy(&number, p, sizeof number);
                is_num = number == number;
                snprintf(text, sizeof text, "%g", number);
            } else if (types[f] == 'N' || types[f] == 'F') {
                take_text(text, (int)sizeof text, p, lengths[f]);
                is_num = parse_number_text(text, decimals[f], &number);
                if (is_num && decimals[f] == 0) snprintf(text, sizeof text, "%.0f", number);
            } else if (types[f] == 'L' || types[f] == 'D' || types[f] == 'M') {
                take_text(text, (int)sizeof text, p, lengths[f]);
            } else {
                take_text(text, (int)sizeof text, p, lengths[f]);
            }
            if (f == sku_i) trim_copy(item->sku, text, (int)sizeof item->sku);
            if (f == desc_i) trim_copy(item->desc, text, (int)sizeof item->desc);
            if (f == bin_i) trim_copy(item->bin, text, (int)sizeof item->bin);
            if (f == vendor_i) trim_copy(item->vendor, text, (int)sizeof item->vendor);
            if (f == qty_i && is_num) {
                item->qty = number;
                item->has_qty = 1;
            }
            if (f == price_i && is_num) {
                item->price = number;
                item->has_price = 1;
            }
            if ((size_t)(p - record) + lengths[f] > record_len) break;
            p += lengths[f];
        }
        if (item->sku[0] || item->desc[0]) g_count++;
    }
    free(record);
    fclose(fp);
    g_shop.live = g_count;
    return 1;
}

static int cmp_sku(const void *a, const void *b) {
    return icmp(((const Item *)a)->sku, ((const Item *)b)->sku);
}

static int choose_shop(const char *arg) {
    char files[64][16];
    char paths[64][NAME];
    int scores[64];
    int nfiles = 0;
    int best = -1;
    int i;
    DIR *dir;
    struct dirent *ent;

    memset(&g_shop, 0, sizeof g_shop);
    if (arg && has_suffix(arg, ".dbf")) {
        const char *slash = strrchr(arg, '/');
        const char *bslash = strrchr(arg, '\\');
        const char *base;
        if (bslash && (!slash || bslash > slash)) slash = bslash;
        if (slash) {
            int n = (int)(slash - arg);
            if (n >= NAME) n = NAME - 1;
            memcpy(g_shop.dir, arg, (size_t)n);
            g_shop.dir[n] = 0;
            base = slash + 1;
        } else {
            strcpy(g_shop.dir, ".");
            base = arg;
        }
        trim_copy(g_shop.file, base, (int)sizeof g_shop.file);
        g_shop.forced = 1;
        load_config(&g_shop);
        trim_copy(g_shop.file, base, (int)sizeof g_shop.file);
        snprintf(g_shop.path, sizeof g_shop.path, "%s", arg);
        return 1;
    }
    snprintf(g_shop.dir, sizeof g_shop.dir, "%s", (arg && arg[0]) ? arg : ".");
    load_config(&g_shop);
    if (g_shop.forced) {
        if (!join_path(g_shop.path, NAME, g_shop.dir, g_shop.file)) return 0;
        return 1;
    }
    dir = opendir(g_shop.dir);
    if (!dir) {
        fprintf(stderr, "Cannot open folder %s\n", g_shop.dir);
        return 0;
    }
    while ((ent = readdir(dir)) != NULL && nfiles < 64) {
        if (!has_suffix(ent->d_name, ".dbf")) continue;
        if ((int)strlen(ent->d_name) > 14) continue;
        trim_copy(files[nfiles], ent->d_name, 16);
        {
            char *p;
            for (p = files[nfiles]; *p; p++) *p = (char)toupper((unsigned char)*p);
        }
        if (!join_path(paths[nfiles], NAME, g_shop.dir, files[nfiles])) continue;
        scores[nfiles] = -1;
        nfiles++;
    }
    closedir(dir);
    if (!nfiles) {
        fprintf(stderr, "No readable DBF files in %s\n", g_shop.dir);
        return 0;
    }
    for (i = 0; i < nfiles; i++) {
        FILE *fp = fopen(paths[i], "rb");
        unsigned char header[32];
        char names[64][12];
        int nfields = 0;
        unsigned short header_len;
        if (!fp) continue;
        if (fread(header, 1, 32, fp) != 32) {
            fclose(fp);
            continue;
        }
        header_len = ru16(header + 8);
        while (nfields < 64 && ftell(fp) < (long)header_len) {
            int c = fgetc(fp);
            unsigned char descb[32];
            if (c == 0x0D || c == EOF) break;
            ungetc(c, fp);
            if (fread(descb, 1, 32, fp) != 32) break;
            take_text(names[nfields], 12, descb, 11);
            if (names[nfields][0]) nfields++;
        }
        fclose(fp);
        scores[i] = field_score(names, nfields);
        if (best < 0 || scores[i] > scores[best] ||
            (scores[i] == scores[best] && strcmp(paths[i], paths[best]) > 0)) {
            best = i;
        }
    }
    if (best < 0 || scores[best] < 6) {
        fprintf(stderr, "None of the DBF files look like an inventory.\n");
        return 0;
    }
    trim_copy(g_shop.file, files[best], (int)sizeof g_shop.file);
    snprintf(g_shop.path, sizeof g_shop.path, "%s", paths[best]);
    return 1;
}

static int edit_ratio(const char *a, const char *b) {
    int la = (int)strlen(a);
    int lb = (int)strlen(b);
    int dp[25][25];
    int i, j;
    if (la == 0 || lb == 0 || la > 24 || lb > 24) return 0;
    for (i = 0; i <= la; i++) dp[i][0] = i;
    for (j = 0; j <= lb; j++) dp[0][j] = j;
    for (i = 1; i <= la; i++) {
        for (j = 1; j <= lb; j++) {
            int cost = a[i - 1] == b[j - 1] ? 0 : 1;
            int del = dp[i - 1][j] + 1;
            int ins = dp[i][j - 1] + 1;
            int sub = dp[i - 1][j - 1] + cost;
            int best = del < ins ? del : ins;
            dp[i][j] = best < sub ? best : sub;
        }
    }
    {
        int mx = la > lb ? la : lb;
        return (mx - dp[la][lb]) * 100 / mx;
    }
}

static int collect_words(const char *text, char words[][24], int cap, int expand) {
    int n = 0;
    const char *p = text;
    while (*p && n < cap) {
        char token[24];
        int k = 0;
        while (*p && !isalnum((unsigned char)*p)) p++;
        if (!*p) break;
        while (*p && isalnum((unsigned char)*p) && k < 23) token[k++] = (char)tolower((unsigned char)*p++);
        while (*p && isalnum((unsigned char)*p)) p++;
        token[k] = 0;
        if (!k) continue;
        snprintf(words[n], 24, "%s", token);
        n++;
        if (expand) {
            int g, m;
            for (g = 0; GROUPS[g][0]; g++) {
                int hit = 0;
                for (m = 0; GROUPS[g][m]; m++) {
                    if (strcmp(GROUPS[g][m], token) == 0) hit = 1;
                }
                if (!hit) continue;
                for (m = 0; GROUPS[g][m] && n < cap; m++) {
                    if (strcmp(GROUPS[g][m], token) == 0) continue;
                    snprintf(words[n], 24, "%s", GROUPS[g][m]);
                    n++;
                }
            }
        }
    }
    return n;
}

static int word_in(char words[][24], int n, const char *needle) {
    int i;
    for (i = 0; i < n; i++) {
        if (strcmp(words[i], needle) == 0) return 1;
    }
    return 0;
}

static int word_hit(const char *word, char doc[][24], int nd) {
    int g, m;
    if (word_in(doc, nd, word)) return 1;
    for (g = 0; GROUPS[g][0]; g++) {
        int in = 0;
        for (m = 0; GROUPS[g][m]; m++) {
            if (strcmp(GROUPS[g][m], word) == 0) in = 1;
        }
        if (!in) continue;
        for (m = 0; GROUPS[g][m]; m++) {
            if (word_in(doc, nd, GROUPS[g][m])) return 1;
        }
    }
    return 0;
}

static int fuzzy_score(const char *query, const Item *item) {
    char needle[128];
    char sku[16];
    char blob[160];
    char original[16][24];
    char expanded[24][24];
    char dword[24][24];
    int noriginal, nexpanded, nd, i, j;
    int matched = 0;
    int best = 0;
    int overlap;
    int score;
    lower_copy(needle, query, (int)sizeof needle);
    squash(needle);
    if (!needle[0]) return 0;
    lower_copy(sku, item->sku, (int)sizeof sku);
    snprintf(blob, sizeof blob, "%s %s %s %s", sku, item->desc, item->bin, item->vendor);
    lower_copy(blob, blob, (int)sizeof blob);
    if (strcmp(needle, sku) == 0) return 100;
    if (strncmp(sku, needle, strlen(needle)) == 0 && needle[0]) return 97;
    if (strstr(blob, needle)) return 92;
    noriginal = collect_words(needle, original, 16, 0);
    nexpanded = collect_words(needle, expanded, 24, 1);
    nd = collect_words(blob, dword, 24, 0);
    if (!noriginal) return 0;
    for (i = 0; i < noriginal; i++) {
        if (word_hit(original[i], dword, nd)) matched++;
    }
    overlap = matched * 100 / noriginal;
    for (i = 0; i < nexpanded; i++) {
        for (j = 0; j < nd; j++) {
            int ratio;
            int gap;
            if (expanded[i][0] != dword[j][0]) continue;
            gap = (int)strlen(expanded[i]) - (int)strlen(dword[j]);
            if (gap < 0) gap = -gap;
            if (gap > 2 && gap > (int)strlen(expanded[i]) / 2) continue;
            ratio = edit_ratio(expanded[i], dword[j]);
            if (ratio > best) best = ratio;
        }
    }
    score = overlap > (best * 90 / 100) ? overlap : (best * 90 / 100);
    if (matched == noriginal && score < 94) score = 94;
    return score;
}

static int price_ok(const Item *item, int has_max, double max_price, int max_in, int has_min, double min_price, int min_in) {
    if (has_max) {
        if (!item->has_price) return 0;
        if (max_in) {
            if (item->price > max_price) return 0;
        } else if (item->price >= max_price) return 0;
    }
    if (has_min) {
        if (!item->has_price) return 0;
        if (min_in) {
            if (item->price < min_price) return 0;
        } else if (item->price <= min_price) return 0;
    }
    return 1;
}

static int parse_amount_at(const char *s, double *out, const char **end) {
    const char *p = s;
    char buf[40];
    int n = 0;
    int saw = 0;
    int dots = 0;
    while (*p == ' ' || *p == '$') p++;
    if (*p == '.') {
        buf[n++] = '0';
    }
    while (*p && n < 38) {
        if (*p == ',') {
            p++;
            continue;
        }
        if (isdigit((unsigned char)*p)) {
            buf[n++] = *p++;
            saw = 1;
            continue;
        }
        if (*p == '.' && dots == 0) {
            buf[n++] = *p++;
            dots = 1;
            saw = 1;
            continue;
        }
        break;
    }
    buf[n] = 0;
    if (!saw) return 0;
    *out = atof(buf);
    if (end) *end = p;
    return 1;
}

static void cut_span(char *text, char *start, const char *end) {
    char *p;
    (void)text;
    for (p = start; p < end && *p; p++) *p = ' ';
}

static void apply_price(char *text, int *has_max, double *max_price, int *max_in, int *has_min, double *min_price, int *min_in) {
    char *between = find_words(text, "between");
    *has_max = *has_min = 0;
    *max_in = *min_in = 1;
    if (between) {
        const char *end = NULL;
        const char *end2 = NULL;
        double a, b;
        const char *p = between + 7;
        if (parse_amount_at(p, &a, &end)) {
            char *andp = find_words((char *)end, "and");
            if (andp && parse_amount_at(andp + 3, &b, &end2)) {
                *has_min = *has_max = 1;
                *min_in = *max_in = 1;
                *min_price = a < b ? a : b;
                *max_price = a > b ? a : b;
                cut_span(text, between, end2);
            }
        }
    }
    if (!*has_max) {
        const char *keys[] = {"at most", "no more than", "under", "below", "less than", "cheaper than", NULL};
        int inclusive[] = {1, 1, 0, 0, 0, 0};
        int k;
        for (k = 0; keys[k]; k++) {
            char *at = find_words(text, keys[k]);
            const char *end = NULL;
            double amount;
            if (!at) continue;
            if (parse_amount_at(at + strlen(keys[k]), &amount, &end)) {
                *has_max = 1;
                *max_in = inclusive[k];
                *max_price = amount;
                cut_span(text, at, end);
                break;
            }
        }
    }
    if (!*has_max) {
        char *orless = find_words(text, "or less");
        if (orless) {
            char *p = orless;
            while (p > text && isspace((unsigned char)p[-1])) p--;
            while (p > text && (isdigit((unsigned char)p[-1]) || p[-1] == '.' || p[-1] == ',' || p[-1] == '$')) p--;
            {
                double amount;
                const char *end = NULL;
                if (parse_amount_at(p, &amount, &end)) {
                    *has_max = 1;
                    *max_in = 1;
                    *max_price = amount;
                    cut_span(text, p, orless + 7);
                }
            }
        }
    }
    if (!*has_min) {
        const char *keys[] = {"at least", "over", "above", "more than", NULL};
        int inclusive[] = {1, 0, 0, 0};
        int k;
        for (k = 0; keys[k]; k++) {
            char *at = find_words(text, keys[k]);
            const char *end = NULL;
            double amount;
            if (!at) continue;
            if (parse_amount_at(at + strlen(keys[k]), &amount, &end)) {
                *has_min = 1;
                *min_in = inclusive[k];
                *min_price = amount;
                cut_span(text, at, end);
                break;
            }
        }
    }
    squash(text);
}

static void strip_filler(char *text) {
    const char *phrases[] = {
        "how much does", "how much for", "how much is", "what does it cost", "price check",
        "price of", "do we have", "search for", "look up", "show me", "find me", "where is",
        "where are", "how many", "on hand", "in stock", NULL
    };
    const char *stops[] = {
        "a", "an", "the", "of", "please", "me", "we", "do", "is", "are", "what", "whats",
        "for", "our", "any", "find", NULL
    };
    char words[32][24];
    char built[160];
    int n, i, w, used = 0;
    int p;
    for (p = 0; phrases[p]; p++) {
        char *at;
        while ((at = find_words(text, phrases[p])) != NULL) cut_span(text, at, at + strlen(phrases[p]));
    }
    squash(text);
    n = collect_words(text, words, 32, 0);
    built[0] = 0;
    for (i = 0; i < n; i++) {
        int skip = 0;
        int add;
        for (w = 0; stops[w]; w++) {
            if (strcmp(words[i], stops[w]) == 0) skip = 1;
        }
        if (skip) continue;
        add = (int)strlen(words[i]);
        if (used + add + 2 >= (int)sizeof built) break;
        if (used) built[used++] = ' ';
        memcpy(built + used, words[i], (size_t)add);
        used += add;
        built[used] = 0;
    }
    snprintf(text, 160, "%s", built);
}

static int is_low(const char *text) {
    const char *phrases[] = {
        "running low", "low stock", "re-order", "reorder", "almost out", "nearly out",
        "short on", "below minimum", "need to order", "what's low", "whats low", NULL
    };
    char buf[160];
    int i;
    snprintf(buf, sizeof buf, "%s", text);
    for (i = 0; phrases[i]; i++) {
        if (find_words(buf, phrases[i])) return 1;
    }
    return 0;
}

static int is_journal(const char *text) {
    return icmp(text, "journal") == 0 || icmp(text, "show journal") == 0 ||
           icmp(text, "show the journal") == 0 || icmp(text, "count log") == 0 ||
           icmp(text, "show count log") == 0 || icmp(text, "show the count log") == 0 ||
           icmp(text, "what did we count") == 0 || icmp(text, "counts we saved") == 0 ||
           icmp(text, "log") == 0;
}

static int cmp_hit(const void *a, const void *b) {
    int ia = *(const int *)a;
    int ib = *(const int *)b;
    if (g_score[ia] != g_score[ib]) return g_score[ib] - g_score[ia];
    return icmp(g_items[ia].sku, g_items[ib].sku);
}

static void fill_hits(int low, int has_max, double max_price, int max_in, int has_min, double min_price, int min_in, const char *text) {
    int i;
    int strong = 0;
    g_nhits = 0;
    g_page = 0;
    g_searching = text[0] != 0;
    for (i = 0; i < g_count; i++) {
        Item *item = &g_items[i];
        int score = 0;
        if (low) {
            if (!item->has_qty || item->qty > g_shop.low_at) continue;
        }
        if (!price_ok(item, has_max, max_price, max_in, has_min, min_price, min_in)) continue;
        if (text[0]) {
            char sku[16];
            lower_copy(sku, item->sku, (int)sizeof sku);
            if (strcmp(sku, text) == 0) score = 100;
            else score = fuzzy_score(text, item);
            if (score <= 0 && !(strlen(text) >= 2 && starts(sku, text))) continue;
            if (strlen(text) >= 2 && starts(sku, text) && score < 96) score = 96;
        }
        g_score[i] = score;
        g_hits[g_nhits++] = i;
        if (score >= 35) strong = 1;
    }
    if (text[0] && strong) {
        int w = 0;
        for (i = 0; i < g_nhits; i++) {
            if (g_score[g_hits[i]] >= 35) g_hits[w++] = g_hits[i];
        }
        g_nhits = w;
    }
    if (text[0]) qsort(g_hits, (size_t)g_nhits, sizeof g_hits[0], cmp_hit);
}

static void show_page(const char *headline) {
    int pages = g_nhits ? (g_nhits + PAGE - 1) / PAGE : 1;
    int start;
    int i;
    if (g_page < 0) g_page = 0;
    if (g_page >= pages) g_page = pages - 1;
    start = g_page * PAGE;
    printf("%s\n", g_shop.name);
    printf("%s  %d live", g_shop.file, g_shop.live);
    if (g_shop.deleted) printf("  %d deleted hidden", g_shop.deleted);
    if (g_shop.truncated) printf("  file ended early");
    printf("\n%s\n", headline);
    for (i = start; i < g_nhits && i < start + PAGE; i++) {
        Item *item = &g_items[g_hits[i]];
        char price[16];
        char qty[16];
        if (item->has_price) snprintf(price, sizeof price, "%8.2f", item->price);
        else snprintf(price, sizeof price, "%8s", "");
        if (item->has_qty) {
            if (item->qty == (double)(long)item->qty) snprintf(qty, sizeof qty, "%6ld", (long)item->qty);
            else snprintf(qty, sizeof qty, "%6.2f", item->qty);
        } else snprintf(qty, sizeof qty, "%6s", "");
        printf("%-12s %-36.36s %-6s %s %s", item->sku, item->desc, item->bin, qty, price);
        if (g_searching) printf("  %3d", g_score[g_hits[i]]);
        printf("\n");
    }
    if (!g_nhits) printf("(no rows)\n");
    printf("page %d of %d   n next   p back   help\n", g_page + 1, pages);
}

static void show_log(void) {
    char path[NAME];
    FILE *fp;
    char lines[20][160];
    int n = 0;
    int i;
    if (!join_path(path, NAME, g_shop.dir, "BACKROOM.LOG")) return;
    fp = fopen(path, "r");
    printf("Count log. The shop file was not changed.\n");
    if (!fp) {
        printf("(no counts yet)\n");
        return;
    }
    while (fgets(lines[n % 20], 160, fp)) {
        n++;
    }
    fclose(fp);
    if (!n) {
        printf("(no counts yet)\n");
        return;
    }
    {
        int start = n > 20 ? n - 20 : 0;
        for (i = start; i < n; i++) fputs(lines[i % 20], stdout);
    }
}

static void save_count(const char *sku, double qty) {
    int i;
    Item *found = NULL;
    char path[NAME];
    FILE *fp;
    time_t now;
    struct tm *stamp;
    for (i = 0; i < g_count; i++) {
        if (icmp(g_items[i].sku, sku) == 0) found = &g_items[i];
    }
    if (!found) {
        printf("No stock number %s\n", sku);
        return;
    }
    if (!join_path(path, NAME, g_shop.dir, "BACKROOM.LOG")) return;
    fp = fopen(path, "a");
    if (!fp) {
        printf("Cannot write %s\n", path);
        return;
    }
    now = time(NULL);
    stamp = gmtime(&now);
    if (stamp) {
        fprintf(fp, "%04d-%02d-%02dT%02d:%02d:%02dZ count %s ", stamp->tm_year + 1900, stamp->tm_mon + 1,
                stamp->tm_mday, stamp->tm_hour, stamp->tm_min, stamp->tm_sec, found->sku);
    } else {
        fprintf(fp, "count %s ", found->sku);
    }
    if (qty == (double)(long)qty) fprintf(fp, "%ld\n", (long)qty);
    else fprintf(fp, "%.2f\n", qty);
    fclose(fp);
    printf("Count saved in BACKROOM.LOG. The shop file was not changed.\n");
    if (found->has_qty) {
        if (found->qty == (double)(long)found->qty) printf("On hand is still %ld.\n", (long)found->qty);
        else printf("On hand is still %.2f.\n", found->qty);
    }
}

static void do_count(char *line) {
    char *last;
    double qty;
    char sku[16];
    const char *end = NULL;
    squash(line);
    if (starts(line, "count ")) line += 6;
    last = strrchr(line, ' ');
    if (!last || !parse_amount_at(last + 1, &qty, &end) || (end && *end) || qty != qty) {
        printf("Enter a number. Example: count LAG-14-2 4\n");
        return;
    }
    *last = 0;
    trim_copy(sku, line, (int)sizeof sku);
    if (!sku[0]) {
        printf("Enter a number. Example: count LAG-14-2 4\n");
        return;
    }
    save_count(sku, qty);
}

static void browse_all(void) {
    int i;
    g_searching = 0;
    g_page = 0;
    g_nhits = g_count;
    for (i = 0; i < g_count; i++) g_hits[i] = i;
}

static void handle(char *line) {
    int low;
    int has_max = 0, has_min = 0, max_in = 1, min_in = 1;
    double max_price = 0, min_price = 0;
    char text[160];
    squash(line);
    if (!line[0]) {
        show_page(g_searching ? "search" : "browse");
        return;
    }
    if (icmp(line, "quit") == 0 || icmp(line, "exit") == 0) exit(0);
    if (icmp(line, "help") == 0 || strcmp(line, "?") == 0) {
        printf("Type a stock number or a description. Misspellings are fine.\n");
        printf("under $1     over $10     between 1 and 4     running low\n");
        printf("count LAG-14-2 4     log     n     p     b     quit\n");
        printf("Counts are written to BACKROOM.LOG. The DBF is not modified.\n");
        return;
    }
    if (icmp(line, "n") == 0 || icmp(line, "next") == 0) {
        g_page++;
        show_page(g_searching ? "search" : "browse");
        return;
    }
    if (icmp(line, "p") == 0 || icmp(line, "back") == 0) {
        g_page--;
        show_page(g_searching ? "search" : "browse");
        return;
    }
    if (icmp(line, "b") == 0 || icmp(line, "browse") == 0) {
        browse_all();
        show_page("browse");
        return;
    }
    if (is_journal(line)) {
        show_log();
        return;
    }
    if (starts(line, "count ") && icmp(line, "count log") != 0) {
        do_count(line);
        return;
    }
    low = is_low(line);
    snprintf(text, sizeof text, "%s", line);
    apply_price(text, &has_max, &max_price, &max_in, &has_min, &min_price, &min_in);
    if (low) text[0] = 0;
    else strip_filler(text);
    lower_copy(text, text, (int)sizeof text);
    squash(text);
    fill_hits(low, has_max, max_price, max_in, has_min, min_price, min_in, text);
    if (low) show_page("low stock");
    else if (has_max || has_min) show_page(text[0] ? "search" : "price");
    else show_page(text[0] ? "search" : "browse");
}

int main(int argc, char **argv) {
    char line[160];
    const char *arg = argc > 1 ? argv[1] : ".";
    printf("Backroom 1.0.0\n");
    printf("Read-only counter. The shop DBF is not modified.\n");
    if (!choose_shop(arg) || !load_dbf(g_shop.path)) return 1;
    qsort(g_items, (size_t)g_count, sizeof g_items[0], cmp_sku);
    browse_all();
    show_page("browse");
    printf("> ");
    fflush(stdout);
    while (fgets(line, (int)sizeof line, stdin)) {
        char *nl = strchr(line, '\n');
        if (nl) *nl = 0;
        nl = strchr(line, '\r');
        if (nl) *nl = 0;
        handle(line);
        printf("> ");
        fflush(stdout);
    }
    return 0;
}
