/* Minimal build shims for Apple's freestanding SecureDT reader. */
#include <stdint.h>
#include <stddef.h>
#define __APPLE_API_PRIVATE 1
typedef uintptr_t vm_offset_t;
typedef size_t vm_size_t;
#define SECURITY_READ_ONLY_LATE(t) t
#define os_add3_overflow(a,b,c,out) (__builtin_add_overflow(a,b,out) || __builtin_add_overflow(*(out),c,out))
_Noreturn void dt_panic(void);
#define panic(...) dt_panic()
/* Iterators needing an allocator are outside the diagnostic path. */
#define kalloc_type(t, flags) (dt_panic(), (t *)0)
#define kfree_type(t, ptr) dt_panic()
int strcmp(const char *, const char *);
