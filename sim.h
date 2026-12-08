#include <inttypes.h>
#include <deque>
#include <cmath>
#include <algorithm>
#include <stdio.h>
#include <stdlib.h>
#include <vector>
#ifndef SIM_CACHE_H
#define SIM_CACHE_H


// Saved values from the CLI params
typedef 
struct {
   uint32_t BLOCKSIZE;
   uint32_t L1_SIZE;
   uint32_t L1_ASSOC;
   uint32_t L2_SIZE;
   uint32_t L2_ASSOC;
   uint32_t PREF_N;
   uint32_t PREF_M;
} cache_params_t;

// Struct for blocks stores block address (index trimmed) and dirty bit
typedef
struct {
   uint32_t address;
   uint8_t dirty;
} block;

// Prefetcher class
class prefetcher {
   public:
      std::deque<int> buffers; // double-ended queue of stream buffers, heads represented by their block addresses
      uint32_t bufferCap; // maximum number of stream buffers
      uint32_t memoryBlocks; // memory blocks per buffer
      uint32_t pf_count = 0; // prefetch counter

      // prefetcher constructor stores how many memory blocks and how many stream buffers
      prefetcher(u_int32_t m, u_int32_t n) {
         bufferCap = n;
         memoryBlocks = m;
      }

      prefetcher() {
         bufferCap = 0;
         memoryBlocks = 0;
      }

      // returns true if prefetcher has requested value, false if not
      bool prefetch(uint32_t blockAddress) {

         // if the prefetcher contains the block address, shift the prefetcher, move to MRU, return true
         for (int i = buffers.size() - 1; i >= 0; i--) {
            if (contains(i, blockAddress)) {
               pf_count += blockAddress + 1 - buffers[i];
               buffers[i] = blockAddress + 1;
               moveMRU(i);
               return true;
            }
         }
         
         // if the all streams are in use, LRU needs to be removed
         if (buffers.size() == bufferCap) {
            removeLRU();
         }

         // new buffer is added to end of deque as MRU
         newBuffer(blockAddress + 1);
         pf_count += memoryBlocks;
         return false;
      }

      bool cacheHitPrefetch(uint32_t blockAddress) {
         // if the prefetcher contains the block address, shift the prefetcher, move to MRU, return true
         for (int i = buffers.size() - 1; i >= 0; i--) {
            if (contains(i, blockAddress)) {
               pf_count += blockAddress + 1 - buffers[i];
               buffers[i] = blockAddress + 1;
               moveMRU(i);
               return true;
            }
         }
         // if the prefetcher does not contain the block address, return false
         return false;
      }

      // pushes a new stream buffer to prefetcher MRU (back of deque)
      void newBuffer(uint32_t in) {
         buffers.push_back(in);
      }
      
      // removes LRU stream buffer (front of deque)
      void removeLRU() {
         buffers.pop_front();
      }

      // moves selected stream buffer to MRU
      void moveMRU(int32_t i) {
         if (i >= buffers.size() - 1) {
            return;
         }
         std::rotate(buffers.begin() + i, buffers.begin() + i + 1, buffers.end());
      }

      bool contains(int index, int blockAddress) {
         // if the block address is greater than or equal to the address stored as the head of the buffer AND
         // if the block address is less than or equal to the end of the buffer, head + m - 1
         // e.g. prefetcher has 5 memory blocks, a, a+1, a+2, a+3, a+4
         // thus contains is true if the inputted address falls between a and a+4
         if (blockAddress >= (buffers[index]) &&  (blockAddress <= (buffers[index] + memoryBlocks - 1))) {
            return true;
         }
         else {
            return false;
         }
      }

      // prints the prefetcher contents
      void printPrefetcher() {
         for (int i = buffers.size() - 1; i >= 0; i--) {
            for (int j = 0; j < memoryBlocks; j++) {
               printf(" %x ", buffers[i] + j);
            }
            printf("\n");
         }
      }

};

// Cache class
class cache {
   public:
      // Next cache layer (nullptr is main memory)
      cache* nextCache = nullptr;
      // cache parameters
      uint32_t size = 0;
      uint32_t assoc = 0;
      uint32_t blocksize = 0;
      uint32_t numsets = 0;
      // vector of deque of blocks to represent cache contents
      // every vector is a set
      // set-associative sets have multiple blocks in a deque (deque chosen for LRU eviction)
      std::vector<std::deque<block>> cacheSets;
      // cache hit/miss/wb/prefetch counts
      uint32_t r_count = 0;
      uint32_t rm_count = 0;
      uint32_t w_count = 0;
      uint32_t wm_count = 0;
      uint32_t wb_count = 0;
      // prefetcher for cache layer
      prefetcher pref;

      // cache constructor initializes cache size, block size, associativity
      cache (uint32_t c, uint32_t b, uint32_t a) {
         size = c;
         blocksize = b;
         assoc = a;
         pref = prefetcher(); // default (0) prefetcher
         numsets = size / (blocksize * assoc);
         cacheSets.resize(numsets); // resize vector to number of sets
      }

      // prints cache contents
      void printCacheContents() {
         // loops through every set
         for (int i = 0; i < cacheSets.size(); i++) {
            if (!cacheSets.at(i).empty()) {
               printf("set %6d: ", i);
               // loops through every way within a set, prints block address and dirty bit of stored blocks
               for (int j = cacheSets.at(i).size() - 1; j >= 0; j--) {
                  printf("%8x %c", cacheSets.at(i).at(j).address / numsets, cacheSets.at(i).at(j).dirty ? 'D' : ' ');
               }
               printf("\n");
            }
         }
      }

      // cache request
      void request(char rw, uint32_t addr) {
         int d; // dirty bit of block (1 if written to)
         if (rw == 'r') {
            r_count++;
            d = 0;
         }
         else if (rw == 'w') {
            w_count++;
            d = 1;
         }
         else {
            printf("Incorrect (r/w) character passed");
            return;
         }

         // trim block offset bits
         uint32_t b = blockAddress(addr);

         // cache hit
         if (hasAddress(b)) {
            moveMRU(b);
            pref.cacheHitPrefetch(b);
            
            if (rw == 'w') {
               dirty(b);
               return;
            }
         }

         // cache miss, prefetcher exists
         else if (pref.bufferCap != 0) {
            // prefetcher has block
            if (pref.prefetch(b)) {
               addBlock(b, d);
               return;
            }

            // prefetcher does not have block (cache miss and prefetcher miss)
            else {
               
               if (rw == 'r') {
                  rm_count++;
               }
               else {
                  wm_count++;
               }
               
               // add block to cache
               addBlock(b, d);

               // send a read request to next cache if exists
               if (nextCache != nullptr) {
                  nextCache->request('r', addr);
               }
            }
         }

         // cache miss with no prefetcher
         else {
            if (rw == 'r') {
               rm_count++;
            }
            else {
               wm_count++;
            }

            // add block to cache
            addBlock(b, d);

            // send a read request to next cache if exists
            if (nextCache != nullptr) {
               nextCache->request('r', addr);
            }
         }
      }

      // makes a given address bit dirty (only done at MRU)
      void dirty(uint32_t addr) {
         // index bit
         int index = getIndex(addr);
         // check and set MRU block to dirty
         if (cacheSets.at(index).back().address == addr) {
            cacheSets.at(index).back().dirty = 1;
         }
         else {
            printf("dirty bit assignment failed");
         }
      }

      // checks if the cache has the block's address
      bool hasAddress(uint32_t blk) {
         uint32_t index = getIndex(blk);

         // check the cache set at the index, return true if match found
         for (int i = cacheSets.at(index).size() - 1; i >= 0; i--) {
            if (cacheSets.at(index)[i].address == blk) {
               return true;
            }
         }
         return false;
      }

      // adds a block to cache
      void addBlock(uint32_t blk, uint8_t dirty) {
         uint32_t index = getIndex(blk);
         // if the cache set is full, evict LRU
         if (cacheSets.at(index).size() == assoc) {
            evictBlock(index);
         }
         // make new block and push to MRU
         block newBlock = {blk, dirty};
         cacheSets.at(index).push_back(newBlock);
      }

      // removes LRU block from a cache set
      void evictBlock(uint32_t idx) {
         // front of deque (LRU) evicted
         block evicted = cacheSets.at(idx).front();
         cacheSets.at(idx).pop_front();
         // writeback if evicted block had a dirty bit
         if (evicted.dirty == 1) {
            if (nextCache != nullptr) {
               // request needs bit shift to turn block address to full address
               nextCache->request('w', evicted.address << (int)log2(blocksize));
            }
            wb_count++;
         }

      }

      // moves a block to the MRU (back of deque)
      void moveMRU(uint32_t addr) {
         uint32_t index = getIndex(addr);
         uint32_t position;
         // get the position of the block
         for (int i = cacheSets.at(index).size() - 1; i >= 0; i--) {
            if (cacheSets.at(index)[i].address == addr) {
               position = i;
               break;
            }
         }
         // rotate to bring to end
         std::rotate(cacheSets.at(index).begin() + position, cacheSets.at(index).begin() + position + 1, cacheSets.at(index).end());
         
      }

      // trims the block offset bits to get the block address from the address
      uint32_t blockAddress(uint32_t addr) {
         return (addr >> int(log2(blocksize)));
      }

      // sets = size / (assoc * blocksize)
      // index bits = log2(sets)
      // modulo by a power of 2, the number of sets
      uint32_t getIndex(uint32_t blk) {
         return blk % (size / (assoc * blocksize));
      }

};

// simulator object (similar to linked list, cache as list node)
class simulator {
   public:
      cache * firstCache;
};

#endif
