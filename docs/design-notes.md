# Design Notes: Cache Hierarchy Simulator


## simulator Object
### member variables
cache * firstCache
- cache objects to be used as linked lists

## cache Object
sets = size / (assoc * blocksize)

Array of Cache Sets

To implement each cache set with LRU, use deque:
- Head: LRU
- Tail: MRU
- Counter for capacity

WBWA policy

- When data is written to, mark as dirty with dirty bit
- when dirty data is evicted, update next cache

## cache behavior

Cache hit
- Cache gets rearranged for MRU
- mark bit as dirty if write operation

Cache miss
- Cache miss
- Send read request to lower level cache
- New block gets added to cache set


### member variables
- nextCache * (cache)
- size (int)
- assoc (int)
- blocksize (int)
- cacheSets (vector\<deque\<block>>>)
    - vector stores all cache sets (fixed number of sets)
    - each deque represents a cache set
    - every cache set deque stores block tag
    - deque separated by index
    - cache set observes LRU eviction
- r_count (int)
- rm_count (int)
- w_count (int)
- wm_count (int)
- wb_count (int)
- pf_count (int)
- pref (prefetcher)

### member functions
- void request(rw, addr)
    - if rw = r, r_count++
    - if rw = w, w_count++

    - if hasAddress()
        - moveMRU()
        - if rw = w, dirty = 1
        - return
    - else if prefetcher != null
        - if pref.prefetch(addr)
            - (prefetch hit)
            - pf_count++
            - addBlock(addr, dirty)
            - return
        - else 
            - (prefetch miss)
            - if rw = r, rm_count++
            - if rw = w, wm_count++
            - addBlock(addr, dirty)
            - if nextCache != nullptr
                - nextCache.request(r, addr)
            
    - else
        - if rw = r, rm_count++
        - if rw = w, wm_count++
        - addBlock(addr, dirty)
        - if nextCache != nullptr
            - nextCache.request(r, addr)

- bool hasAddress(int addr)
    - bit shift to isolate index
    - check vector at index index
    - check deque for match
    - return true if match found

- void addBlock(int addr, int dirty)
    - get tag bits from address
    - make a new block (tag, dirty)
    - if cacheSet is full
        - evictBlock()
    - add block to cacheSets[index]

- void evictBlock(int idx)
    - remove LRU from cacheSets
    - if removed block is dirty
        - if nextCache is not null (nextCache is not main memory)
            - nextCache.request(w, addr)
        - wb_count++
        
- void moveMRU(int addr)
    - bit shift to isolate index
    - check vector at index index
    - rearrange deque to put addr to MRU
        
- int blockAddress(int addr)
    - bit shift address to remove block offset, return block address

- int getIndex(int addr)
    - bit shift address to remove block offset and tag, return index

## block struct
### member variables
- tag (int)
- dirty (int)


## prefetcher
### member variables
- n (int) stream buffers
- m (int) memory blocks
- buffers (deque\<int>) to represent stream buffer heads
    - stream buffers observe LRU, organized in deque
    - check stream buffers in MRU->LRU order
    - int represents block address
    - front is LRU, back is MRU

### member functions
- bool prefetch(int blockAddress)
    - Iterate through each buffer to check if prefetched value exists
        - If prefetched value found, set stream buffer head to value + 1, move to MRU in deque, return 1
    - If prefetched value not found, call removeLRU() and newBuffer(), return 0
- void newBuffer(int blockAddress)
    - appends a new buffer (int) to the deque
- void removeLRU()
    - removes the LRU buffer from the queue
- void moveMRU()
    - move buffer to MRU in buffer list
- bool contains(int blockAddress)
    - checks if prefetcher has requested block address
- void printPrefetcher()
    - for every int in buffers, print out all prefetched memory blocks