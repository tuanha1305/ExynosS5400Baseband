#include "S5400.h"

static const struct s5400_board boards[] = {
#include "boards.inc"
};

const struct s5400_board *s5400_board_lookup(uint32_t id, uint32_t rev)
{
    for (size_t i = 0; i < sizeof(boards) / sizeof(boards[0]); ++i)
        if (boards[i].overlay_id == id && boards[i].revision == rev)
            return &boards[i];
    return NULL;
}
