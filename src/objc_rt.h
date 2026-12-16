/*
 * objc_rt.h - a tiny, SDK-free bridge to the Objective-C runtime and AppKit.
 *
 * Nothing here comes from Apple's proprietary SDK. At build time the binary
 * links only against libSystem (whose open-source headers and stubs ship with
 * Zig). At run time it dlopen()s libobjc, Foundation and AppKit, which every
 * macOS installation carries in its dyld shared cache, and talks to them
 * through objc_msgSend.
 *
 * objc_msgSend is a trampoline, not a variadic function: every call must go
 * through a pointer cast to the exact C signature of the method. MSG() does
 * that cast. Getting it wrong is silent memory corruption on arm64, so every
 * call site spells out its argument types.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef OBJC_RT_H
#define OBJC_RT_H

#include <dlfcn.h>
#include <stddef.h>
#include <stdio.h>

typedef void *id;
typedef void *SEL;
typedef void *Class;
typedef void (*IMP)(void);
typedef double CGFloat;
typedef long NSInteger;
typedef unsigned long NSUInteger;
#if defined(__aarch64__)
typedef _Bool BOOL; /* arm64 ABI: BOOL is bool   */
#else
typedef signed char BOOL; /* x86_64 ABI: BOOL is signed char */
#endif
#define YES ((BOOL)1)
#define NO ((BOOL)0)
#define nil ((id)0)

typedef struct { CGFloat x, y; } NSPoint;
typedef struct { CGFloat width, height; } NSSize;
typedef struct { NSPoint origin; NSSize size; } NSRect;
typedef struct { CGFloat top, left, bottom, right; } NSEdgeInsets;

static inline NSRect rect(CGFloat x, CGFloat y, CGFloat w, CGFloat h) {
    NSRect r = {{x, y}, {w, h}};
    return r;
}

static struct {
    void *msgSend;
    void *msgSend_stret; /* x86_64 only: methods returning large structs */
    Class (*getClass)(const char *);
    SEL (*sel)(const char *);
    Class (*allocateClassPair)(Class, const char *, size_t);
    void (*registerClassPair)(Class);
    BOOL (*addMethod)(Class, SEL, IMP, const char *);
} rt;

/* Typed message send: MSG(return_type, arg_types...)(receiver, S("sel:"), args...) */
#define MSG(RET, ...) ((RET(*)(id, SEL, ##__VA_ARGS__))rt.msgSend)
#define S(name) rt.sel(name)
#define CLS(name) ((id)rt.getClass(name))

static int rt_load(void) {
    static const char *const libs[] = {
        "/usr/lib/libobjc.A.dylib",
        "/System/Library/Frameworks/Foundation.framework/Foundation",
        "/System/Library/Frameworks/AppKit.framework/AppKit",
    };
    void *objc = NULL;
    for (size_t i = 0; i < sizeof libs / sizeof libs[0]; i++) {
        void *h = dlopen(libs[i], RTLD_LAZY | RTLD_GLOBAL);
        if (!h) {
            fprintf(stderr, "dlopen(%s) failed: %s\n", libs[i], dlerror());
            return 0;
        }
        if (i == 0) objc = h;
    }
    rt.msgSend = dlsym(objc, "objc_msgSend");
    rt.msgSend_stret = dlsym(objc, "objc_msgSend_stret"); /* NULL on arm64: fine */
    *(void **)&rt.getClass = dlsym(objc, "objc_getClass");
    *(void **)&rt.sel = dlsym(objc, "sel_registerName");
    *(void **)&rt.allocateClassPair = dlsym(objc, "objc_allocateClassPair");
    *(void **)&rt.registerClassPair = dlsym(objc, "objc_registerClassPair");
    *(void **)&rt.addMethod = dlsym(objc, "class_addMethod");
    if (!rt.msgSend || !rt.getClass || !rt.sel || !rt.allocateClassPair ||
        !rt.registerClassPair || !rt.addMethod) {
        fprintf(stderr, "Objective-C runtime symbols missing\n");
        return 0;
    }
    return 1;
}

/* -[NSView bounds] returns a 32-byte struct: x86_64 needs objc_msgSend_stret. */
static inline NSRect rt_bounds(id view) {
#if defined(__x86_64__)
    return ((NSRect(*)(id, SEL))rt.msgSend_stret)(view, S("bounds"));
#else
    return ((NSRect(*)(id, SEL))rt.msgSend)(view, S("bounds"));
#endif
}

/* ---- Foundation helpers ------------------------------------------------- */

static inline id str(const char *s) {
    return MSG(id, const char *)(CLS("NSString"), S("stringWithUTF8String:"), s);
}

static inline const char *cstr(id nsstring) {
    return nsstring ? MSG(const char *)(nsstring, S("UTF8String")) : "";
}

static inline id array(id *items, NSUInteger n) {
    return MSG(id, id *, NSUInteger)(CLS("NSArray"), S("arrayWithObjects:count:"), items, n);
}

static inline id alloc_init(const char *cls) {
    return MSG(id)(MSG(id)(CLS(cls), S("alloc")), S("init"));
}

/* ---- AppKit helpers ------------------------------------------------------ */

static inline id rgba(CGFloat r, CGFloat g, CGFloat b, CGFloat a) {
    return MSG(id, CGFloat, CGFloat, CGFloat, CGFloat)(
        CLS("NSColor"), S("colorWithSRGBRed:green:blue:alpha:"), r, g, b, a);
}

static inline id sys_color(const char *name) { return MSG(id)(CLS("NSColor"), S(name)); }

static inline id with_alpha(id color, CGFloat a) {
    return MSG(id, CGFloat)(color, S("colorWithAlphaComponent:"), a);
}

/* weight: -0.4 light, 0 regular, 0.23 medium, 0.3 semibold, 0.4 bold, 0.56 heavy */
static inline id font(CGFloat size, CGFloat weight) {
    return MSG(id, CGFloat, CGFloat)(CLS("NSFont"), S("systemFontOfSize:weight:"), size, weight);
}

static inline void no_autoresize(id view) {
    MSG(void, BOOL)(view, S("setTranslatesAutoresizingMaskIntoConstraints:"), NO);
}

static inline id label(const char *text, CGFloat size, CGFloat weight, id color) {
    id l = MSG(id, id)(CLS("NSTextField"), S("labelWithString:"), str(text));
    MSG(void, id)(l, S("setFont:"), font(size, weight));
    if (color) MSG(void, id)(l, S("setTextColor:"), color);
    MSG(void, NSInteger)(l, S("setLineBreakMode:"), 4 /* truncating tail */);
    no_autoresize(l);
    return l;
}

static inline id wrapping_label(const char *text, CGFloat size, CGFloat weight, id color) {
    id l = MSG(id, id)(CLS("NSTextField"), S("wrappingLabelWithString:"), str(text));
    MSG(void, id)(l, S("setFont:"), font(size, weight));
    if (color) MSG(void, id)(l, S("setTextColor:"), color);
    MSG(void, BOOL)(l, S("setSelectable:"), NO);
    no_autoresize(l);
    return l;
}

/* SF Symbols (macOS 11+). Returns nil when the symbol is unavailable. */
static inline id symbol_view(const char *name, CGFloat points, CGFloat weight, id tint) {
    id img = MSG(id, id, id)(CLS("NSImage"), S("imageWithSystemSymbolName:accessibilityDescription:"),
                             str(name), nil);
    if (!img) return nil;
    id cfg = MSG(id, CGFloat, CGFloat)(CLS("NSImageSymbolConfiguration"),
                                       S("configurationWithPointSize:weight:"), points, weight);
    img = MSG(id, id)(img, S("imageWithSymbolConfiguration:"), cfg);
    id v = MSG(id, id)(CLS("NSImageView"), S("imageViewWithImage:"), img);
    if (tint) MSG(void, id)(v, S("setContentTintColor:"), tint);
    no_autoresize(v);
    return v;
}

enum { H = 0, V = 1 };
enum { ALIGN_TOP = 3, ALIGN_LEADING = 5, ALIGN_CENTER_X = 9, ALIGN_CENTER_Y = 10 };

static inline id stack(int orientation, id *views, NSUInteger n, CGFloat spacing, NSInteger align) {
    id s = MSG(id, id)(CLS("NSStackView"), S("stackViewWithViews:"), array(views, n));
    MSG(void, NSInteger)(s, S("setOrientation:"), orientation);
    MSG(void, CGFloat)(s, S("setSpacing:"), spacing);
    MSG(void, NSInteger)(s, S("setAlignment:"), align);
    no_autoresize(s);
    return s;
}

static inline void insets(id stackview, CGFloat t, CGFloat l, CGFloat b, CGFloat r) {
    NSEdgeInsets e = {t, l, b, r};
    MSG(void, NSEdgeInsets)(stackview, S("setEdgeInsets:"), e);
}

/* Auto Layout: a.<anchor_a> == b.<anchor_b> + constant */
static inline void pin(id a, const char *anchor_a, id b, const char *anchor_b, CGFloat constant) {
    id c = MSG(id, id, CGFloat)(MSG(id)(a, S(anchor_a)), S("constraintEqualToAnchor:constant:"),
                                MSG(id)(b, S(anchor_b)), constant);
    MSG(void, BOOL)(c, S("setActive:"), YES);
}

static inline void pin_edges(id inner, id outer, CGFloat inset) {
    pin(inner, "leadingAnchor", outer, "leadingAnchor", inset);
    pin(inner, "trailingAnchor", outer, "trailingAnchor", -inset);
    pin(inner, "topAnchor", outer, "topAnchor", inset);
    pin(inner, "bottomAnchor", outer, "bottomAnchor", -inset);
}

static inline void fix_size(id view, const char *anchor, CGFloat value) {
    id c = MSG(id, CGFloat)(MSG(id)(view, S(anchor)), S("constraintEqualToConstant:"), value);
    MSG(void, BOOL)(c, S("setActive:"), YES);
}

static inline void min_size(id view, const char *anchor, CGFloat value) {
    id c = MSG(id, CGFloat)(MSG(id)(view, S(anchor)), S("constraintGreaterThanOrEqualToConstant:"), value);
    MSG(void, BOOL)(c, S("setActive:"), YES);
}

static inline id menu_item(const char *title, const char *action, const char *key) {
    id item = MSG(id)(CLS("NSMenuItem"), S("alloc"));
    return MSG(id, id, SEL, id)(item, S("initWithTitle:action:keyEquivalent:"), str(title),
                                action ? S(action) : NULL, str(key ? key : ""));
}

static inline id menu(const char *title) {
    return MSG(id, id)(MSG(id)(CLS("NSMenu"), S("alloc")), S("initWithTitle:"), str(title));
}

static inline void menu_add(id m, id item) { MSG(void, id)(m, S("addItem:"), item); }

static inline void menu_sep(id m) { menu_add(m, MSG(id)(CLS("NSMenuItem"), S("separatorItem"))); }

#endif /* OBJC_RT_H */
