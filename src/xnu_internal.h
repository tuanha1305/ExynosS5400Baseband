#include "S5400Boot.h"

enum s5400_result s5400_xnu_admit(const struct s5400_board *board);
bool s5400_stallion_platform(const struct s5400_board *board);
bool s5400_xnu_probe_enabled(void);
enum s5400_result s5400_xnu_log_rc(const struct s5400_rc *rc, struct s5400_report *out);
