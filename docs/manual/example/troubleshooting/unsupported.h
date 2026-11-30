// A header with things that bridgefex does not wrap yet.
#pragma once

#include <map>
#include <string>

namespace bad {

template <typename T>
T twice(T value);

class Registry {
public:
    Registry();
    std::map<std::string, int> counts() const;
    int operator[](int index) const;
};

}  // namespace bad
