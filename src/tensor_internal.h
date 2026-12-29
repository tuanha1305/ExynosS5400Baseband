#ifndef S5400_TENSOR_INTERNAL_H
#define S5400_TENSOR_INTERNAL_H
#include "S5400Pixel.h"

const struct s5400_window *s5400_pixel_region(const struct s5400_board *b, unsigned index);
bool s5400_tensor_valid(const struct s5400_pixel_ops *ops);
bool s5400_tensor_sample(const struct s5400_pixel_ops *ops, const struct s5400_pin *pin, bool *high);
bool s5400_tensor_drive(const struct s5400_pixel_ops *ops, const struct s5400_pin *pin, bool high);
bool s5400_tensor_power(struct s5400_pixel *s);
bool s5400_tensor_coherent(struct s5400_pixel *s);
bool s5400_tensor_restore(struct s5400_pixel *s);
bool s5400_tensor_arm(struct s5400_pixel *s);
bool s5400_tensor_disarm(struct s5400_pixel *s);
#endif
