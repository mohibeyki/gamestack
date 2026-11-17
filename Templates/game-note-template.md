---
tags:
  - Game
igdb_id: {{ igdb_id }}
title: {{ title | yaml }}
cover: {{ cover | yaml }}
Platform: {{ platform }}
Status: {{ status }}
"Release Date": {{ release_date }}
"Metacritic Score": {{ metacritic_score }}
{% if genres_list | length > 1 %}
Genres:
{% for g in genres_list %}
  - {{ g }}
{% endfor %}
{% else %}
Genres: {{ genres | yaml }}
{% endif %}
{% if publishers_list | length > 1 %}
Publishers:
{% for p in publishers_list %}
  - {{ p }}
{% endfor %}
{% else %}
Publishers: {{ publishers | yaml }}
{% endif %}
{% if developers_list | length > 1 %}
Developers:
{% for d in developers_list %}
  - {{ d }}
{% endfor %}
{% else %}
Developers: {{ developers | yaml }}
{% endif %}
---
