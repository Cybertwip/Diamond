// SPDX-License-Identifier: GPL-2.0-only
/* The production guard and full patched mdp5_kms_init run with counted I/O. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define EPROBE_DEFER 517
#define IS_ERR(p) ((intptr_t)(p) < 0 && (intptr_t)(p) >= -4095)
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define DRM_DEV_ERROR(...) ((void)0)
#define MDP5_INTF_NUM_MAX 1
#define REG_MDP5_INTF_TIMING_ENGINE_EN(i) (i)
#define REG_MDP5_INTF_FRAME_LINE_COUNT_EN(i) ((i)+10)
struct device_node { int id; };
struct device { int id; struct device_node *of_node; };
struct platform_device { struct device dev; };
struct backlight_device { struct device dev; bool enabled; };
struct msm_gem_address_space { int unused; };
struct msm_kms { struct msm_gem_address_space *aspace; };
struct mdp_kms { int unused; };
struct mdp5_hw { struct { int connect[1], base[1]; } intf; };
struct mdp5_cfg { struct mdp5_hw *hw; };
struct drm_device {
    struct device *dev;
    void *dev_private;
    struct { int min_width, min_height, max_width, max_height; } mode_config;
    int max_vblank_count;
    bool vblank_disable_immediate;
};
struct msm_drm_private { struct msm_kms *kms; };
struct mdp5_kms {
    struct mdp_kms base;
    struct platform_device *pdev;
    struct mdp5_cfg *cfg;
    struct drm_device *dev;
};
static struct device_node panel_node={1}, backlight_node={2}, mdp_node={3}, mdss_node={4}, wrong_node={5};
static struct backlight_device backlight={.dev={.id=3},.enabled=true};
static struct platform_device platform={.dev={.id=4,.of_node=&mdp_node}};
static struct platform_device mdss_platform={.dev={.id=5,.of_node=&mdss_node}};
struct msm_mdss { int unused; };
static struct msm_mdss mdss_state;
static struct msm_gem_address_space aspace;
static struct mdp5_hw hardware={{{0},{1}}};
static struct mdp5_cfg config={&hardware};
static struct msm_kms kms;
static struct msm_drm_private private={&kms};
static struct drm_device drm={.dev=&platform.dev,.dev_private=&private};
static struct mdp5_kms mdp={.pdev=&platform,.cfg=&config,.dev=&drm};
static const int kms_funcs;
static int matching_board=1, panel_exists=1, panel_enabled=1, phandle_exists=1, bound=1;
static int panel_refs, node_refs, device_refs, lookups, disables, clocks, registers;
static int backlight_error, mdp_error, mdss_error, populate_error;
static bool decode_checked;
static void diamond_splash_predecode_once(void) {
    assert(decode_checked || backlight.enabled);
    decode_checked=true;
}
static int supplier_exists=1, supplier_matches=1, supplier_refs;
static int mdss_inits, populates, automatic_dma, unguarded_reset, unguarded_dma, destroys;
static bool of_machine_is_compatible(const char *name) { assert(!strcmp(name,"alcatel,9006w")); return matching_board; }
static bool of_device_is_compatible(struct device_node *node,const char *name) {
    if (!strcmp(name,"qcom,mdss")) return node==&mdss_node;
    assert(!strcmp(name,"qcom,msm8916-mdp5")); return node==&mdp_node;
}
static struct device_node *of_find_compatible_node(void *from, const char *type, const char *name) {
    assert(!from && !type && !strcmp(name,"alcatel,9006w-hx8279a"));
    lookups++; if (!panel_exists) return NULL; panel_refs++; return &panel_node;
}
static bool of_device_is_available(struct device_node *node) { assert(node==&panel_node); return panel_enabled; }
static struct device_node *of_parse_phandle(struct device_node *node,const char *name,int index) {
    assert(!strcmp(name,"backlight") && index==0);
    if (node==&mdss_node) {
        if (!supplier_exists) return NULL;
        if (!supplier_matches) {supplier_refs++;return &wrong_node;}
    } else {
        assert(node==&panel_node);
        if (!phandle_exists) return NULL;
    }
    node_refs++;return &backlight_node;
}
static void of_node_put(struct device_node *node) {
    if (!node) return;
    if (node==&panel_node) panel_refs--;
    else if (node==&wrong_node) supplier_refs--;
    else {assert(node==&backlight_node);node_refs--;}
}
static struct backlight_device *of_find_backlight_by_node(struct device_node *node) {
    assert(node==&backlight_node); if (!bound) return NULL; device_refs++; return &backlight;
}
static void put_device(struct device *dev) { assert(dev==&backlight.dev); device_refs--; }
static int dev_err_probe(struct device *dev,int error,const char *text) { (void)dev;(void)text; return error; }
static void dev_info(struct device *dev,const char *text) { (void)dev;(void)text; }
static int backlight_disable(struct backlight_device *bl) {
    assert(bl==&backlight && clocks==0 && registers==0 && decode_checked); disables++;
    if (backlight_error) return backlight_error;
    bl->enabled=false; return 0;
}
static struct msm_mdss *msm_mdss_init(struct platform_device *p,bool is_mdp5) {
    assert(p==&mdss_platform && is_mdp5);
    mdss_inits++;
    if (matching_board && backlight.enabled) unguarded_reset++;
    return mdss_error?(void *)(intptr_t)mdss_error:&mdss_state;
}
static void platform_set_drvdata(struct platform_device *p,struct msm_mdss *state) {
    assert(p==&mdss_platform && state==&mdss_state);
}
static int of_platform_populate(struct device_node *node,void *matches,void *lookup,struct device *parent) {
    assert(node==&mdss_node && !matches && !lookup && parent==&mdss_platform.dev);
    populates++;automatic_dma++;
    if (matching_board && backlight.enabled) unguarded_dma++;
    return populate_error;
}
static void msm_mdss_destroy(struct msm_mdss *state) {assert(state==&mdss_state);destroys++;}
static struct mdp_kms *to_mdp_kms(struct msm_kms *value) { assert(value==&kms);return &mdp.base; }
static struct mdp5_kms *to_mdp5_kms(struct mdp_kms *value) { assert(value==&mdp.base);return &mdp; }
static struct platform_device *to_platform_device(struct device *dev) { assert(dev==&platform.dev);return &platform; }
static int mdp5_init(struct platform_device *p,struct drm_device *d) {
    assert(p==&platform && d==&drm && (!matching_board || !backlight.enabled));
    clocks++; return mdp_error;
}
static int mdp_kms_init(struct mdp_kms *value,const int *funcs) { assert(value==&mdp.base && funcs==&kms_funcs);return 0; }
static struct mdp5_cfg *mdp5_cfg_get_config(struct mdp5_cfg *cfg) {return cfg;}
static int pm_runtime_get_sync(struct device *dev) {(void)dev;return 0;}
static int pm_runtime_put_sync(struct device *dev) {(void)dev;return 0;}
static bool mdp5_cfg_intf_is_virtual(int value) {return value!=0;}
static void mdp5_write(struct mdp5_kms *value,int reg,int data) {
    assert(value==&mdp && (!matching_board || !backlight.enabled));(void)reg;(void)data;registers++;
}
static void mdelay(int delay) {assert(delay==16);}
static struct msm_gem_address_space *msm_kms_init_aspace(struct drm_device *dev) {assert(dev==&drm);return &aspace;}
static int modeset_init(struct mdp5_kms *value) {assert(value==&mdp);return 0;}
#include "takeover-production.h"
int main(int argc,char **argv) {
    assert(argc==2);
    int expected=0;
    const char *name=argv[1];
    bool early=!strncmp(name,"mdss-",5);
    if (early) name+=5;
    if (!strcmp(name,"other-board")) matching_board=0;
    else if (!strcmp(name,"no-panel")) {panel_exists=0;expected=-ENODEV;}
    else if (!strcmp(name,"disabled-panel")) {panel_enabled=0;expected=-ENODEV;}
    else if (!strcmp(name,"no-phandle")) {phandle_exists=0;expected=-EINVAL;}
    else if (!strcmp(name,"unbound")) {bound=0;expected=-EPROBE_DEFER;}
    else if (!strcmp(name,"no-supplier")) {assert(early);supplier_exists=0;expected=-EINVAL;}
    else if (!strcmp(name,"wrong-supplier")) {assert(early);supplier_matches=0;expected=-EINVAL;}
    else if (!strcmp(name,"backlight-error")) {backlight_error=-EIO;expected=-EIO;}
    else if (!strcmp(name,"mdp-error")) {mdp_error=-EBUSY;expected=-EBUSY;}
    else if (!strcmp(name,"init-error")) {assert(early);mdss_error=-EBUSY;expected=-EBUSY;}
    else if (!strcmp(name,"populate-error")) {assert(early);populate_error=-EINVAL;expected=-EINVAL;}
    else if (!strcmp(name,"other-device")) {
        platform.dev.of_node=&wrong_node;
        assert(diamond_pixi7_splash_guard(&platform.dev)==0);
        assert(!lookups && !disables && backlight.enabled);return 0;
    }
    else assert(!strcmp(name,"normal") || !strcmp(name,"legacy") || !strcmp(name,"retry"));
    if (early) {
        if (!strcmp(name,"retry")) {
            bound=0;
            assert(mdss_probe(&mdss_platform)==-EPROBE_DEFER);
            assert(!mdss_inits && !populates && !automatic_dma && !disables);
            assert(backlight.enabled && !panel_refs && !node_refs && !device_refs);
            bound=1;
        }
        assert(mdss_probe(&mdss_platform)==expected);
        assert(!panel_refs && !node_refs && !device_refs && !supplier_refs);
        if (!strcmp(name,"legacy")) {
            assert(backlight.enabled && !disables && mdss_inits==1 && automatic_dma==1);
            assert(unguarded_reset==1 && unguarded_dma==1);return 0;
        }
        assert(!unguarded_reset && !unguarded_dma);
        if (expected && !mdss_error && !populate_error) {
            assert(!mdss_inits && !populates && !automatic_dma && backlight.enabled);
        } else {
            assert(mdss_inits==1 && populates==!mdss_error);
            assert(backlight.enabled==!matching_board && disables==matching_board);
            assert(destroys==!!populate_error);
            if (!expected && matching_board) {
                assert(mdp5_kms_init(&drm)==0);
                assert(disables==2 && !backlight.enabled);
            }
        }
        return 0;
    }
    assert(mdp5_kms_init(&drm)==expected);
    assert(!panel_refs && !node_refs && !device_refs && !supplier_refs);
    if (expected && !mdp_error) assert(!clocks && !registers && backlight.enabled);
    else {
        assert(clocks==1 && registers==(mdp_error?0:2));
        assert(backlight.enabled==!matching_board);
        assert(disables==matching_board && lookups==matching_board);
    }
    return 0;
}
