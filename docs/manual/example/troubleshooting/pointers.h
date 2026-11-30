// A raw pointer result: C++ does not say who owns it.
#pragma once

namespace bad {

class Node {
public:
    Node();
    Node* next();
};

}  // namespace bad
