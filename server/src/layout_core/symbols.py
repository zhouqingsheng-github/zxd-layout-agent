"""床品的显示符号；全部位于真实床体内，不参与容量和碰撞计算。"""

from shapely.geometry import LineString, Point, Polygon, mapping


def bed_symbol(bed, room_net):
    x,y,xx,yy=bed.bounds
    width,height=xx-x,yy-y
    if width>height:
        low=room_net.boundary.distance(Point(x,(y+yy)/2))
        high=room_net.boundary.distance(Point(xx,(y+yy)/2))
        origin=(x,y) if low<=high+1e-6 else (xx,y)
        short=(0,height)
        along=(width,0) if low<=high+1e-6 else (-width,0)
    else:
        low=room_net.boundary.distance(Point((x+xx)/2,y))
        high=room_net.boundary.distance(Point((x+xx)/2,yy))
        origin=(x,yy) if high<=low+1e-6 else (x,y)
        short=(width,0)
        along=(0,-height) if high<=low+1e-6 else (0,height)
    def xy(s,t):
        return (origin[0]+short[0]*s+along[0]*t,origin[1]+short[1]*s+along[1]*t)
    def rectangle(s,ss,t,tt,radius=0):
        outline=Polygon([xy(s,t),xy(ss,t),xy(ss,tt),xy(s,tt)])
        return outline.buffer(-radius,join_style=2).buffer(radius,quad_segs=6) if radius else outline
    pillow=rectangle(.18,.82,.06,.24,min(.04,min(width,height)*.04))
    cover=rectangle(.06,.94,.32,.96,.025)
    folds=[LineString([xy(.06,t),xy(.94,t)]) for t in (.32,.36)]
    return dict(pillow=pillow,cover=cover,folds=folds)


def display_symbol(bed, room_net):
    value=bed_symbol(bed,room_net)
    return dict(pillow=mapping(value["pillow"]),cover=mapping(value["cover"]),
                folds=[mapping(line) for line in value["folds"]])
