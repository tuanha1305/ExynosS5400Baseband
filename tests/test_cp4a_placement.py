import copy
import unittest

from tools import cp4a_placement as p


class PlacementTests(unittest.TestCase):
    # Synthetic resources. No phone addresses or measurements.
    def setUp(self):
        self.record = dict(initrd=[0x88000000, 0x88002703], resources=[
            ["System RAM", 0x80000000, 0x90000000],
            ["Kernel code", 0x84010000, 0x84500000],
            ["reserved", 0x84500000, 0x84600000],
            ["Kernel data", 0x84600000, 0x84800000],
            ["reserved", 0x88000000, 0x88003000],
            ["reserved", 0x89000000, 0x89002000],
        ])

    def layout(self, record=None, size=0x1fed, exclusions=()):
        return p.resources(record or self.record, size, (65536, 8 << 20), exclusions)

    def test_lost_low_bits(self):
        view = self.layout()
        self.assertEqual(view.image, (0x84000000, 0x84800000))
        self.assertEqual(list(view.offsets), [0, 8, 16])
        self.assertEqual(list(self.layout(size=8192).offsets), [0])

    def test_ambiguous_or_missing_resource(self):
        for i in range(len(self.record["resources"])):
            for duplicate in (True, False):
                record = copy.deepcopy(self.record)
                rows = record["resources"]
                if duplicate:
                    rows.append(rows[i])
                else:
                    rows.pop(i)
                with self.subTest(i=i, duplicate=duplicate), self.assertRaises(ValueError):
                    self.layout(record)

    def test_bounds(self):
        for i, field in [(0, 2), (1, 1), (1, 2), (2, 1), (3, 1), (3, 2), (4, 2), (5, 2)]:
            record = copy.deepcopy(self.record)
            record["resources"][i][field] += -0x7000000 if i == 0 else 1
            with self.subTest(i=i, field=field), self.assertRaises(ValueError):
                self.layout(record)
        for size in (0, 39, 4096, 8193, p.BLOCK + 1):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.layout(size=size)

    def test_no_intersection(self):
        for address in (0x84000000, 0x847fffff, 0x88002fff, 0x89001fff):
            with self.subTest(address=address), self.assertRaises(ValueError):
                self.layout(exclusions=[(address, address + 1)])

    def test_tail(self):
        layout = self.layout()
        rows = self.record["resources"]
        start, end = p.check_extension(layout, rows, [])
        self.assertEqual(end - start, 2 << 20)
        with self.assertRaises(ValueError):
            p.check_extension(layout, rows, [(end-1, end)])
        with self.assertRaises(ValueError):
            p.check_extension(layout, rows + [["reserved", end-1, end]], [])
        with self.assertRaises(ValueError):
            p.check_extension(layout, [["System RAM", start, end-1]], [])
        self.assertEqual(p.check_extension(layout, rows, [(end, end+1)]), (start, end))

    def test_reject_unpinned_kernel(self):
        with self.assertRaises(ValueError):
            p.image_layout(b"not a kernel")
