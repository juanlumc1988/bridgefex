using Shop;
using Shop.Catalog;

// SHOP_LIBRARY names the shared library (or put it next to the application).
var apples = new Item("apples", new Price { Amount = 2.5, Unit = Unit.Kilo });
Console.WriteLine($"name: {apples.Name()} | price: {apples.Price().Amount} {apples.Price().Unit}");

using (var basket = new Basket())
{
    basket.Add(apples); // the basket owns the item now: `apples` is closed
    basket.Add(new Item("milk", new Price { Amount = 1.2, Unit = Unit.Litre }));
    Console.WriteLine($"size: {basket.Size()}");
    Console.WriteLine($"total: {basket.Total()}");
    Console.WriteLine($"labels: [{string.Join(", ", basket.Labels())}]");
    Console.WriteLine($"names with an 'a': {basket.CountIf(name => name.Contains('a'))}");
    Console.WriteLine($"first: {basket.At(0).Name()}"); // borrowed from the basket
}

try
{
    apples.Name();
}
catch (ObjectDisposedException error)
{
    Console.WriteLine($"closed object: {error.GetType().Name}");
}

using (var empty = new Basket())
{
    try
    {
        empty.Total();
    }
    catch (BridgefexException error) // the C++ exception, as a .NET exception
    {
        Console.WriteLine($"{error.StatusName}: {error.Message}");
    }
}

try
{
    Functions.Discount(10.0, 150);
}
catch (BridgefexException error)
{
    Console.WriteLine($"{error.StatusName}: {error.Message}");
}

// A subclass overrides a virtual method of the C++ class: C++ runs it.
using (var basket = new Basket())
{
    basket.Add(new Organic("pears", new Price { Amount = 3.0, Unit = Unit.Kilo }));
    Console.WriteLine($"labels: [{string.Join(", ", basket.Labels())}]");
}

class Organic : Item
{
    public Organic(string name, Price price) : base(name, price) { }

    public override string Label() => "organic " + base.Label();
}
