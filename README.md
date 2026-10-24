```mermaid
graph TD;
        __start__([<p>__start__</p>]):::first
        world_builder(world_builder)
        narrative_director(narrative_director)
        ending_evaluator(ending_evaluator)
        commit(commit)
        character_director(character_director)
        __end__([<p>__end__</p>]):::last
        __start__ --> world_builder;
        commit -.-> __end__;
        commit -.-> character_director;
        ending_evaluator --> commit;
        narrative_director --> ending_evaluator;
        world_builder --> narrative_director;
        character_director --> __end__;
        classDef default fill:#f2f0ff,line-height:1.2
        classDef first fill-opacity:0
        classDef last fill:#bfb6fc
```
