/* SPDX-License-Identifier: GPL-2.0-only */
/* Host fixture for the actual patched MSM routines, not a second implementation.
 * No kernel, hardware, USB or device-node access is performed.
 */
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define IS_ENABLED(option) (option)
#define GFP_KERNEL 0
#define MSM_MMU_IOMMU 1
#define ERR_PTR(err) ((void *)(intptr_t)(err))
#define IS_ERR(ptr) ((uintptr_t)(ptr) >= (uintptr_t)-4095)
#define IS_ERR_OR_NULL(ptr) (!(ptr) || IS_ERR(ptr))
#define PTR_ERR(ptr) ((int)(intptr_t)(ptr))
#define ERR_CAST(ptr) ((void *)(ptr))
typedef int atomic_t;
typedef uint64_t u64;
#define SZ_16M UINT64_C(0x1000000)
#define max_t(type, a, b) ((type)(a) > (type)(b) ? (type)(a) : (type)(b))
#define GENMASK_ULL(hi, lo) ((UINT64_MAX << (lo)) & (UINT64_MAX >> (63 - (hi))))

struct device;
struct device_node { int mdp5, adreno306; };
struct iommu_domain_geometry { u64 aperture_start, aperture_end; };
struct iommu_domain { int allocated; struct iommu_domain_geometry geometry; };
struct dma_iommu_mapping { struct iommu_domain *domain; int references; };
struct iommu_group { struct device *members[2]; int count; };
struct device {
	struct device_node *of_node;
	struct device *parent;
	struct dma_iommu_mapping *mapping;
	struct iommu_domain *current_domain;
	struct iommu_group *group;
	int mapped, arm_dma_ops, coherent;
};
struct msm_mmu;
struct msm_mmu_funcs {
	void (*detach)(struct msm_mmu *mmu);
	void (*destroy)(struct msm_mmu *mmu);
};
struct msm_mmu {
	struct device *dev;
	const struct msm_mmu_funcs *funcs;
};
struct drm_device { struct device *dev; };
struct platform_device { struct device dev; };
struct msm_gpu { int unused; };
struct adreno_smmu_priv { void (*set_stall)(void *, bool); void *cookie; };
struct msm_gem_address_space { struct msm_mmu *mmu; };

static struct iommu_domain identity_domain, legacy_domain, foreign_domain;
static struct dma_iommu_mapping legacy_mapping;
static struct iommu_group group;
static struct device_node mdp_node;
static struct platform_device pdev;
static struct device parent, other;
static struct msm_gpu gpu;
static struct adreno_smmu_priv adreno_smmu;
static int gpu_mode, fault_handlers, stalls;
static int alcatel_board, domain_alloc_error, object_alloc_error;
static int attach_error_once, aspace_alloc_error;
static int live_domains, live_objects, live_aspaces;
static int domain_allocations, domain_frees, object_frees;
static int arch_detaches, mapping_releases, private_detaches, attach_calls;
static int group_gets, group_puts, info_logs, error_logs;
static char events[128];
static size_t event_count;

static void event(char value)
{
	assert(event_count + 1 < sizeof(events));
	events[event_count++] = value;
	events[event_count] = 0;
}

static int device_iommu_mapped(struct device *d) { return d->mapped; }
static int of_machine_is_compatible(const char *name)
{
	assert(!strcmp(name, "alcatel,9006w"));
	return alcatel_board;
}
static int of_device_is_compatible(struct device_node *node, const char *name)
{
	if (!strcmp(name, "qcom,mdp5"))
		return node && node->mdp5;
	assert(!strcmp(name, "qcom,adreno-306.0"));
	return node && node->adreno306;
}
#define to_dma_iommu_mapping(d) ((d)->mapping)
static struct iommu_domain *iommu_get_domain_for_dev(struct device *d)
{
	return d->current_domain;
}
static struct iommu_group *iommu_group_get(struct device *d)
{
	if (d->group)
		group_gets++;
	return d->group;
}
static void iommu_group_put(struct iommu_group *g)
{
	assert(g == &group);
	group_puts++;
}
static int iommu_group_for_each_dev(struct iommu_group *g, void *data,
				  int (*fn)(struct device *, void *))
{
	for (int i = 0; i < g->count; ++i) {
		int ret = fn(g->members[i], data);
		if (ret)
			return ret;
	}
	return 0;
}
static struct iommu_domain *iommu_paging_domain_alloc(struct device *d)
{
	struct iommu_domain *domain;
	assert(d == &pdev.dev);
	if (domain_alloc_error)
		return ERR_PTR(domain_alloc_error);
	domain = calloc(1, sizeof(*domain));
	assert(domain);
	domain->allocated = 1;
	domain->geometry.aperture_start = 0;
	domain->geometry.aperture_end = UINT64_C(0xffffffff);
	live_domains++;
	domain_allocations++;
	return domain;
}
static void iommu_domain_free(struct iommu_domain *domain)
{
	/* A missing detach in failure cleanup must make the fixture fail. */
	assert(pdev.dev.current_domain != domain);
	assert(domain->allocated && live_domains > 0);
	live_domains--;
	domain_frees++;
	event('F');
	free(domain);
}
static void iommu_set_pgtable_quirks(struct iommu_domain *domain,
				    unsigned long quirks)
{
	assert(domain->allocated);
	assert(quirks == 0);
}
static void *kzalloc(size_t size, int flags)
{
	void *p;
	(void)flags;
	if (object_alloc_error)
		return NULL;
	p = calloc(1, size);
	assert(p);
	live_objects++;
	return p;
}
static void kfree(void *p)
{
	assert(p && live_objects > 0);
	live_objects--;
	object_frees++;
	free(p);
}
static void atomic_set(atomic_t *value, int v) { *value = v; }
static void msm_mmu_init(struct msm_mmu *mmu, struct device *d,
			 const struct msm_mmu_funcs *functions, int type)
{
	assert(type == MSM_MMU_IOMMU);
	mmu->dev = d;
	mmu->funcs = functions;
}
static void arm_iommu_detach_device(struct device *d)
{
	assert(d->mapping == &legacy_mapping);
	assert(d->current_domain == legacy_mapping.domain);
	assert(d->group && d->group->count == 1);
	assert(legacy_mapping.references == 2);
	d->current_domain = &identity_domain;
	legacy_mapping.references--;
	d->mapping = NULL;
	d->arm_dma_ops = 0;
	arch_detaches++;
	event('D');
}
static void arm_iommu_release_mapping(struct dma_iommu_mapping *mapping)
{
	assert(mapping == &legacy_mapping);
	assert(mapping->references == 1);
	assert(pdev.dev.current_domain != mapping->domain);
	mapping->references--;
	mapping_releases++;
	event('R');
}
static int iommu_attach_device(struct iommu_domain *domain, struct device *d)
{
	attach_calls++;
	event('A');
	if (!d->group)
		return -ENODEV;
	if (d->group->count != 1)
		return -EINVAL;
	/* Exact 6.12.121 core ownership rule for these fixture domains. */
	if (d->current_domain != &identity_domain)
		return -EBUSY;
	if (attach_error_once) {
		int result = attach_error_once;
		attach_error_once = 0;
		return result;
	}
	d->current_domain = domain;
	return 0;
}
static void iommu_detach_device(struct iommu_domain *domain, struct device *d)
{
	assert(d->current_domain == domain);
	assert(d->group && d->group->count == 1);
	d->current_domain = &identity_domain;
	private_detaches++;
	event('d');
}
static void dev_info(struct device *d, const char *format, ...)
{
	(void)d; (void)format; info_logs++;
}
static void dev_err(struct device *d, const char *format, ...)
{
	(void)d; (void)format; error_logs++;
}
static void drm_info(struct drm_device *d, const char *format, ...)
{
	(void)d; (void)format;
}
static struct msm_gem_address_space *msm_gem_address_space_create(
		struct msm_mmu *mmu, const char *name, uint64_t start, uint64_t size)
{
	struct msm_gem_address_space *aspace;
	if (!strcmp(name, "mdp_kms")) {
		assert(!gpu_mode);
		assert(start == 0x1000 && size == UINT64_C(0xfffff000));
	} else {
		assert(!strcmp(name, "gpu") && gpu_mode);
		assert(start == SZ_16M && size == UINT64_C(0xff000000));
	}
	if (aspace_alloc_error)
		return ERR_PTR(aspace_alloc_error);
	aspace = calloc(1, sizeof(*aspace));
	assert(aspace);
	aspace->mmu = mmu;
	live_aspaces++;
	return aspace;
}

static void *dev_get_drvdata(struct device *d)
{
	assert(d == &pdev.dev);
	return &adreno_smmu;
}
static void msm_fault_handler(void) { }
static void iommu_set_fault_handler(struct iommu_domain *domain,
		void (*handler)(void), void *data)
{
	assert(gpu_mode && domain == pdev.dev.current_domain && data);
	assert(handler == msm_fault_handler);
	fault_handlers++;
}
static void set_stall(void *cookie, bool enabled)
{
	assert(cookie == &gpu && enabled && pdev.dev.current_domain->allocated);
	stalls++;
}

/* Extracted unchanged from the copied, patched upstream C files by the test. */
#include "drm-domain-production.h"

static void setup(int legacy)
{
	mdp_node.mdp5 = !gpu_mode;
	mdp_node.adreno306 = gpu_mode;
	adreno_smmu.set_stall = set_stall;
	adreno_smmu.cookie = &gpu;
	alcatel_board = 1;
	pdev.dev.of_node = &mdp_node;
	pdev.dev.parent = &parent;
	pdev.dev.mapped = 1;
	pdev.dev.coherent = 1;
	pdev.dev.group = &group;
	group.members[0] = &pdev.dev;
	group.count = 1;
	legacy_mapping.domain = &legacy_domain;
	legacy_mapping.references = 2;
	pdev.dev.current_domain = legacy ? &legacy_domain : &identity_domain;
	pdev.dev.mapping = legacy ? &legacy_mapping : NULL;
	pdev.dev.arm_dma_ops = legacy;
}
static struct msm_mmu *create_mmu(void)
{
	return gpu_mode ? msm_iommu_gpu_new(&pdev.dev, &gpu, 0) :
		msm_iommu_new(&pdev.dev, 0);
}
static struct msm_gem_address_space *create_aspace(struct drm_device *drm)
{
	return gpu_mode ? adreno_iommu_create_address_space(&gpu, &pdev, 0) :
		msm_kms_init_aspace(drm);
}
static void dispose(struct msm_mmu *mmu)
{
	assert(mmu && !IS_ERR(mmu));
	mmu->funcs->detach(mmu);
	mmu->funcs->destroy(mmu);
}
static void check_empty(void)
{
	assert(!live_domains && !live_objects && !live_aspaces);
	assert(domain_allocations == domain_frees);
	assert(group_gets == group_puts);
	assert(pdev.dev.coherent == 1);
}
int main(int argc, char **argv)
{
	struct msm_mmu *mmu;
	struct msm_gem_address_space *aspace;
	struct drm_device drm = { .dev = &pdev.dev };
	const char *name;
	int expected = 0;
	assert(argc == 2);
	name = argv[1];
	if (!strncmp(name, "gpu-", 4)) {
		gpu_mode = 1;
		name += 4;
	}
	setup(strcmp(name, "no-mapping") && strcmp(name, "aspace-no-iommu"));
	if (!strcmp(name, "no-iommu") || !strcmp(name, "aspace-no-iommu")) {
		pdev.dev.mapped = 0;
		mmu = create_mmu();
		assert(mmu == NULL && !domain_allocations && !arch_detaches);
		if (!strcmp(name, "aspace-no-iommu"))
			assert(create_aspace(&drm) == NULL);
		check_empty();
		return 0;
	}
	if (!strcmp(name, "domain-allocation-failure")) {
		domain_alloc_error = -ENOMEM; expected = -ENOMEM;
	} else if (!strcmp(name, "object-allocation-failure")) {
		object_alloc_error = 1; expected = -ENOMEM;
	} else if (!strcmp(name, "foreign-with-mapping")) {
		pdev.dev.current_domain = &foreign_domain; expected = -EBUSY;
	} else if (!strcmp(name, "foreign-without-mapping")) {
		pdev.dev.current_domain = &foreign_domain; pdev.dev.mapping = NULL;
		pdev.dev.arm_dma_ops = 0; expected = -EBUSY;
	} else if (!strcmp(name, "shared-group")) {
		group.count = 2; group.members[1] = &other; expected = -EBUSY;
	} else if (!strcmp(name, "missing-group")) {
		pdev.dev.group = NULL; expected = -ENODEV;
	} else if (!strcmp(name, "other-board")) {
		alcatel_board = 0; expected = -EBUSY;
	} else if (!strcmp(name, "other-device")) {
		mdp_node.mdp5 = 0; mdp_node.adreno306 = 0; expected = -EBUSY;
	} else if (!strcmp(name, "original-bug") || !strcmp(name, "non-arm-legacy")) {
		expected = -EBUSY;
	}
	if (expected) {
		struct iommu_domain *before = pdev.dev.current_domain;
		struct dma_iommu_mapping *mapping = pdev.dev.mapping;
		int dma_ops = pdev.dev.arm_dma_ops;
		mmu = create_mmu();
		assert(IS_ERR(mmu) && PTR_ERR(mmu) == expected);
		assert(pdev.dev.current_domain == before && pdev.dev.mapping == mapping);
		assert(pdev.dev.arm_dma_ops == dma_ops && legacy_mapping.references == 2);
		assert(!arch_detaches && !mapping_releases);
		assert(!fault_handlers && !stalls);
		check_empty();
		return 0;
	}
	if (!strcmp(name, "aspace-allocation-failure")) {
		aspace_alloc_error = -ENOMEM;
		aspace = create_aspace(&drm);
		assert(IS_ERR(aspace) && PTR_ERR(aspace) == -ENOMEM);
		assert(private_detaches == 1 && pdev.dev.current_domain == &identity_domain);
		assert(strstr(events, "DRAdF"));
		check_empty();
		aspace_alloc_error = 0;
		aspace = create_aspace(&drm);
		assert(!IS_ERR(aspace));
		dispose(aspace->mmu); free(aspace); live_aspaces--;
		check_empty();
		return 0;
	}
	if (!strcmp(name, "attach-failure-retry")) {
		attach_error_once = -EIO;
		mmu = create_mmu();
		assert(IS_ERR(mmu) && PTR_ERR(mmu) == -EIO);
		assert(pdev.dev.current_domain == &identity_domain);
		assert(!pdev.dev.mapping && !pdev.dev.arm_dma_ops && !legacy_mapping.references);
		assert(arch_detaches == 1 && mapping_releases == 1);
		check_empty();
	}
	mmu = create_mmu();
	assert(mmu && !IS_ERR(mmu));
	assert(!pdev.dev.mapping && !pdev.dev.arm_dma_ops);
	if (strcmp(name, "no-mapping")) {
		assert(arch_detaches == 1 && mapping_releases == 1);
		assert(!legacy_mapping.references && strstr(events, "DRA"));
	} else {
		assert(!arch_detaches && !mapping_releases);
	}
	assert(fault_handlers == gpu_mode && stalls == gpu_mode);
	dispose(mmu);
	check_empty();
	if (!strcmp(name, "repeat-bind")) {
		mmu = create_mmu();
		assert(!IS_ERR(mmu));
		dispose(mmu);
		assert(arch_detaches == 1 && mapping_releases == 1 && attach_calls == 2);
		assert(fault_handlers == 2 * gpu_mode && stalls == 2 * gpu_mode);
		check_empty();
	}
	return 0;
}
