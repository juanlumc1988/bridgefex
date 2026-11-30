import shop
from shop import catalog

shop.load("./libshop.so")  # or set SHOP_LIBRARY

apples = catalog.Item("apples", catalog.Price(2.5, catalog.Unit.Kilo))
print("name:", apples.name(), "| price:", apples.price())

with catalog.Basket() as basket:
    basket.add(apples)  # the basket owns the item now: `apples` is closed
    basket.add(catalog.Item("milk", catalog.Price(1.2, catalog.Unit.Litre)))
    print("size:", basket.size())
    print("total:", basket.total())
    print("labels:", basket.labels())
    print("names with an 'a':", basket.count_if(lambda name: "a" in name))
    print("first:", basket.at(0).name())  # borrowed from the basket

try:
    apples.name()
except ValueError as error:
    print("closed object:", error)

with catalog.Basket() as empty:
    try:
        empty.total()
    except shop.Error as error:  # the C++ exception, as a Python exception
        print(error.status_name + ":", error)

try:
    catalog.discount(10.0, 150)
except shop.Error as error:
    print(error.status_name + ":", error)


# A subclass overrides a virtual method of the C++ class: C++ runs it.
class Organic(catalog.Item):
    def label(self):
        return "organic " + super().label()


with catalog.Basket() as basket:
    basket.add(Organic("pears", catalog.Price(3.0, catalog.Unit.Kilo)))
    print("labels:", basket.labels())
