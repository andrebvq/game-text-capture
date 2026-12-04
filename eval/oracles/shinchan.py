"""Shin-chan: 51 hand-labelled dialogue intervals on a 3 s grid (from the old sessions/_eval/evaluate.py),
for sessions/shinchan/20261201_225645 only.

Coarse: there is no completion time, so only "a capture near the line" can be scored, and a
same-count timer already scores 49-51 of 51 at the trigger's capture rates. Use it to catch
variants that do worse than the timer, not to rank variants. A real oracle (for example from the
red "next" marker that appears when a line is complete) is still to be built.
"""
LINES = [(66, 69), (75, 75), (84, 84), (96, 96), (102, 105), (114, 114), (135, 135), (138, 141), (156, 156),
         (192, 192), (195, 201), (270, 270), (273, 282), (288, 288), (291, 291), (303, 303), (321, 321),
         (384, 387), (408, 408), (414, 414), (417, 417), (420, 426), (435, 435), (441, 441), (453, 453),
         (459, 459), (477, 477), (483, 483), (489, 489), (504, 504), (522, 522), (528, 531), (543, 543),
         (546, 546), (552, 552), (561, 561), (564, 564), (576, 576), (582, 582), (585, 585), (588, 588),
         (591, 591), (594, 594), (600, 600), (606, 606), (612, 612), (615, 615), (618, 618), (621, 621),
         (633, 633), (660, 675)]
