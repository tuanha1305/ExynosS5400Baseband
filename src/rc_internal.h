#ifndef S5400_RC_INTERNAL_H
#define S5400_RC_INTERNAL_H
#include "S5400Boot.h"

enum s5400_result s5400_root_cap(const struct s5400_host *host, uint8_t *offset);
enum s5400_result s5400_rc_train(const struct s5400_rc *rc, bool runtime,
                                 struct s5400_report *out);
#endif
