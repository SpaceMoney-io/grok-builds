import cadquery as cq

diameter = float(params["diameter"])
hole = float(params["hole_diameter"])
height = float(params["overall_z"])

model = (
    cq.Workplane("XY")
    .circle(diameter / 2.0)
    .extrude(height)
    .faces(">Z")
    .hole(hole)
)
