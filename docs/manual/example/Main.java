import java.util.Arrays;

import shop.BridgefexException;
import shop.catalog.Basket;
import shop.catalog.Functions;
import shop.catalog.Item;
import shop.catalog.Price;
import shop.catalog.Unit;

public class Main {
    // A subclass overrides a virtual method of the C++ class: C++ runs it.
    static class Organic extends Item {
        Organic(String name, Price price) {
            super(name, price);
        }

        @Override
        public String label() {
            return "organic " + super.label();
        }
    }

    public static void main(String[] args) {
        Item apples = new Item("apples", new Price(2.5, Unit.KILO));
        System.out.println("name: " + apples.name() + " | price: " + apples.price());

        try (Basket basket = new Basket()) {
            basket.add(apples); // the basket owns the item now: `apples` is closed
            basket.add(new Item("milk", new Price(1.2, Unit.LITRE)));
            System.out.println("size: " + basket.size());
            System.out.println("total: " + basket.total());
            System.out.println("labels: " + Arrays.toString(basket.labels()));
            System.out.println("names with an 'a': " + basket.countIf(name -> name.contains("a")));
            System.out.println("first: " + basket.at(0).name()); // borrowed from the basket
        }

        try {
            apples.name();
        } catch (IllegalStateException error) {
            System.out.println("closed object: " + error.getClass().getSimpleName());
        }

        try (Basket empty = new Basket()) {
            empty.total();
        } catch (BridgefexException error) { // the C++ exception, as a Java exception
            System.out.println(error.statusName() + ": " + error.getMessage());
        }

        try {
            Functions.discount(10.0, 150);
        } catch (BridgefexException error) {
            System.out.println(error.statusName() + ": " + error.getMessage());
        }

        try (Basket basket = new Basket()) {
            basket.add(new Organic("pears", new Price(3.0, Unit.KILO)));
            System.out.println("labels: " + Arrays.toString(basket.labels()));
        }
    }
}
