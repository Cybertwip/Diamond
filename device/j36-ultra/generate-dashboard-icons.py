#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Draw original, antialiased dashboard symbols into the shared alpha atlas."""
from pathlib import Path
from PIL import Image, ImageDraw
import math

SIDE, STEP, Y = 80, 84, 800
S = 4

def artwork(index):
    image = Image.new("L", (96*S, 96*S))
    draw = ImageDraw.Draw(image)
    def box(bounds):
        return tuple(round(v*S) for v in bounds)
    def ellipse(bounds, fill=255):
        draw.ellipse(box(bounds), fill=fill)
    def rounded(bounds, radius, fill=255):
        draw.rounded_rectangle(box(bounds), radius=round(radius*S), fill=fill)
    def polygon(points, fill=255):
        draw.polygon([tuple(round(v*S) for v in p) for p in points], fill=fill)
    def line(points, width=7, fill=255):
        draw.line([tuple(round(v*S) for v in p) for p in points],
                  fill=fill, width=round(width*S), joint="curve")
        for x,y in (points[0], points[-1]):
            ellipse((x-width/2,y-width/2,x+width/2,y+width/2), fill)
    def arc(cx,cy,r,start,end,width=7):
        points = [(cx+r*math.cos(math.radians(a)),cy+r*math.sin(math.radians(a)))
                  for a in range(start,end+1,3)]
        line(points,width)
    if index == 0:  # controller
        rounded((8,25,88,75),22)
        rounded((21,17,75,53),15)
        line([(24,50),(44,50)],7,0)
        line([(34,40),(34,60)],7,0)
        for x,y in [(66,41),(76,51),(66,61),(56,51)]:
            ellipse((x-4,y-4,x+4,y+4),0)
    elif index == 1:  # media
        rounded((8,17,88,79),13)
        rounded((15,24,81,72),8,0)
        polygon([(37,33),(37,63),(63,48)])
    elif index == 2:  # Firefox ESR's packaged application mark
        return Image.open(Path(__file__).parent / "assets/ui/firefox-esr-mark.png").convert("L").resize((80,80))
    elif index == 3:  # settings gear
        for n in range(8):
            angle = n*math.pi/4
            points = [(48+r*math.cos(angle+a),48+r*math.sin(angle+a))
                      for r,a in [(27,-.23),(41,-.14),(41,.14),(27,.23)]]
            polygon(points)
        ellipse((15,15,81,81))
        ellipse((35,35,61,61),0)
    elif index == 4:  # wireless
        for r in (48,32,16):
            arc(48,75,r,225,315,8)
        ellipse((43,69,53,79))
    elif index == 5:  # storage
        rounded((11,12,85,84),13)
        rounded((19,20,77,59),7,0)
        line([(23,68),(55,68)],5,0)
        ellipse((66,65,74,73),0)
    elif index == 6:  # speaker
        rounded((9,35,31,61),4)
        polygon([(25,35),(48,17),(48,79),(25,61)])
        arc(48,48,21,-47,47,7)
        arc(48,48,36,-43,43,7)
    elif index == 7:  # headphones
        arc(48,48,34,180,360,9)
        rounded((10,46,30,78),8)
        rounded((66,46,86,78),8)
    elif index == 8:  # sun
        ellipse((28,28,68,68))
        for n in range(8):
            a=n*math.pi/4
            line([(48+29*math.cos(a),48+29*math.sin(a)),
                  (48+42*math.cos(a),48+42*math.sin(a))],6)
    elif index == 9:  # joystick
        ellipse((28,9,68,49))
        rounded((43,39,53,72),4)
        rounded((12,65,84,83),9)
    elif index == 10:  # clock
        ellipse((9,9,87,87))
        ellipse((17,17,79,79),0)
        line([(48,25),(48,48),(65,57)],7)
    elif index == 11:  # theme
        ellipse((9,9,87,87))
        ellipse((17,17,79,79),0)
        draw.pieslice(box((17,17,79,79)),90,270,fill=255)
    return image.resize((SIDE,SIDE),Image.Resampling.LANCZOS)

def update_atlas(atlas):
    for index in range(12):
        x = index*STEP+2
        atlas.paste(artwork(index),(x,Y+2))

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path(__file__).resolve().parent / "assets/ui/font.a8")
    parser.add_argument("--output", type=Path, required=True, help="separate atlas output; committed assets use generate-localized-font.py --update-source")
    args = parser.parse_args()
    committed = Path(__file__).resolve().parent / "assets/ui/font.a8"
    if args.output.resolve() == committed.resolve():
        parser.error("refresh the committed font and provenance together with generate-localized-font.py --update-source")
    atlas = Image.frombytes("L",(1024,1024),args.input.read_bytes())
    update_atlas(atlas)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(atlas.tobytes())
