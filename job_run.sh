#!/bin/bash
#DSUB -n tt
#DSUB -q {{ dsub_queue }}
#DSUB -rpn {{ dsub_nprocs }}
#DSUB -nn {{ dsub_nnodes }}
{{ dsub_exclusive }}#DSUB -o {{ dsub_stdout }}
#DSUB -e {{ dsub_stderr }}
