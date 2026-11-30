// A small C++ library for the manual: a catalog of items and a basket.
#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace shop {

// How an item is sold.
enum class Unit : std::uint8_t { Piece, Kilo, Litre };

// A value type: it crosses the boundary by value.
struct Price {
    double amount;
    Unit unit;
};

// A class with a virtual method, so that other languages can override it (see directors).
class Item {
public:
    Item(const std::string& name, Price price);
    virtual ~Item();

    std::string name() const;
    Price price() const;
    void rename(const std::string& name);

    // The text that the basket shows for the item.
    virtual std::string label() const;

private:
    std::string name_;
    Price price_;
};

class Basket {
public:
    Basket();

    // The basket owns the item from now on.
    void add(std::unique_ptr<Item> item);
    std::size_t size() const;

    // A reference to an item that the basket owns; throws std::out_of_range.
    const Item& at(std::size_t index) const;

    // Throws std::logic_error if the basket is empty.
    double total() const;

    // The labels of the items (it runs Item::label() of each one).
    std::vector<std::string> labels() const;

    // How many names satisfy the predicate.
    std::size_t count_if(const std::function<bool(const std::string&)>& predicate) const;

private:
    std::vector<std::unique_ptr<Item>> items_;
};

// Throws std::invalid_argument if percent is not in 0..100.
double discount(double amount, std::int32_t percent);

}  // namespace shop
