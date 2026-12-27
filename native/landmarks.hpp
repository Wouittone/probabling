#pragma once
// The wrapper verifies that the weighted sum of the base metrics is a
// lower bound for this query. The owning NumPy arrays outlive the search.
using LandmarkInput = std::vector<std::pair<double, std::vector<U32>>>;

class LandmarkPotential {
  struct Component {
    double half;
    const Id *from, *to;
  };
  std::vector<Component> rows;
  Id s, t;

public:
  LandmarkPotential(Id start, Id end, Id n, const LandmarkInput &tables)
      : s(start), t(end) {
    for (auto &[weight, pair] : tables) {
      if (!(weight > 0) || !std::isfinite(weight) || pair.size() != 2 ||
          pair[0].size() != n || pair[1].size() != n)
        throw std::invalid_argument("Invalid landmark weight or distances");
      rows.push_back({weight / 2, pair[0].data(), pair[1].data()});
    }
  }
  bool empty() const { return rows.empty(); }
  double operator()(Id v) const {
    // Triangle inequalities for L -> x and x -> M hold on directed
    // arcs even when L != M. The max of consistent bounds remains
    // consistent. Clipping a saturated distance preserves the inequality.
    double answer = 0;
    for (auto [half, a, b] : rows) {
      double f = a[v], r = b[v];
      double onward = std::max({0., a[t] - f, r - b[t]});
      double so_far = std::max({0., f - a[s], b[s] - r});
      answer += half * (onward - so_far);
    }
    return answer;
  }
};
