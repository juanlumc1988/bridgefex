use shop::catalog::{discount, Basket, Item, ItemBase, ItemVirtuals, Price, Unit};

// A value of Rust overrides a virtual method of the C++ class: C++ runs it.
struct Organic;

impl ItemVirtuals for Organic {
    fn label(&self, base: &ItemBase<'_>) -> shop::Result<String> {
        Ok(format!("organic {}", base.label()?))
    }
}

fn main() -> shop::Result<()> {
    let apples = Item::new("apples", Price { amount: 2.5, unit: Unit::KILO })?;
    println!("name: {} | price: {:?}", apples.name()?, apples.price()?);

    {
        let mut basket = Basket::new()?;
        basket.add(apples)?; // the basket owns the item now: `apples` has been moved
        basket.add(Item::new("milk", Price { amount: 1.2, unit: Unit::LITRE })?)?;
        println!("size: {}", basket.size()?);
        println!("total: {}", basket.total()?);
        println!("labels: {:?}", basket.labels()?);
        println!("names with an 'a': {}", basket.count_if(|name| name.contains('a'))?);
        println!("first: {}", basket.at(0)?.name()?); // borrowed from the basket
    }

    if let Err(error) = Basket::new()?.total() {
        // the C++ exception, as an Err
        println!("{:?}: {}", error.kind(), error.message());
    }
    if let Err(error) = discount(10.0, 150) {
        println!("{:?}: {}", error.kind(), error.message());
    }

    let mut basket = Basket::new()?;
    basket.add(Item::derive(Organic, "pears", Price { amount: 3.0, unit: Unit::KILO })?)?;
    println!("labels: {:?}", basket.labels()?);
    Ok(())
}
