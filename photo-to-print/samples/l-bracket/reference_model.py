import cadquery as cq

length = float(params["overall_x"])
depth = float(params["overall_y"])
height = float(params["overall_z"])
thick = float(params["thickness"])

foot = cq.Workplane("XY").box(length, depth, thick, centered=(True, True, False))
back = (
    cq.Workplane("XY")
    .box(thick, depth, height, centered=(True, True, False))
    .translate((-length / 2.0 + thick / 2.0, 0, 0))
)
model = foot.union(back)
