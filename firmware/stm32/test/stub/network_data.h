#define AI_NETWORK_DATA_ACTIVATIONS_SIZE 1

/* The real array is const; test_secret.c changes a weight to see the model change. */
extern ai_u64 s_network_weights_array_u64[4];
