#include "catalog.h"

#include <cstdio>
#include <stdexcept>
#include <utility>

namespace shop {

Item::Item(const std::string& name, Price price) : name_(name), price_(price) {}

Item::~Item() = default;

std::string Item::name() const
{
    return name_;
}

Price Item::price() const
{
    return price_;
}

void Item::rename(const std::string& name)
{
    name_ = name;
}

std::string Item::label() const
{
    char text[64];
    std::snprintf(text, sizeof text, "%.2f", price_.amount);
    return name_ + " (" + text + ")";
}

Basket::Basket() = default;

void Basket::add(std::unique_ptr<Item> item)
{
    items_.push_back(std::move(item));
}

std::size_t Basket::size() const
{
    return items_.size();
}

const Item& Basket::at(std::size_t index) const
{
    if (index >= items_.size()) {
        throw std::out_of_range("no item at that position");
    }
    return *items_[index];
}

double Basket::total() const
{
    if (items_.empty()) {
        throw std::logic_error("the basket is empty");
    }
    double sum = 0.0;
    for (const auto& item : items_) {
        sum += item->price().amount;
    }
    return sum;
}

std::vector<std::string> Basket::labels() const
{
    std::vector<std::string> result;
    for (const auto& item : items_) {
        result.push_back(item->label());
    }
    return result;
}

std::size_t Basket::count_if(const std::function<bool(const std::string&)>& predicate) const
{
    std::size_t count = 0;
    for (const auto& item : items_) {
        if (predicate(item->name())) {
            ++count;
        }
    }
    return count;
}

double discount(double amount, std::int32_t percent)
{
    if (percent < 0 || percent > 100) {
        throw std::invalid_argument("percent must be in 0..100");
    }
    return amount * (100 - percent) / 100.0;
}

}  // namespace shop
