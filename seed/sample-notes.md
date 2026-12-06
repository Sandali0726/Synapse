# Lecture 9: Longest Common Subsequence

The longest common subsequence (LCS) of two strings is the longest sequence of
characters that appears in both, in order but not necessarily contiguous. For
"ABCBDAB" and "BDCABA" one LCS is "BCBA".

LCS is a classic dynamic programming problem. Define L[i][j] as the LCS length
of the first i characters of X and the first j characters of Y. If X[i] == Y[j]
then L[i][j] = L[i-1][j-1] + 1, otherwise L[i][j] = max(L[i-1][j], L[i][j-1]).
Filling the table bottom-up takes O(mn) time.

The same table idea gives the edit distance between two strings, and a
space-optimised version keeps only two rows of the table.

## Sequence alignment

Sequence alignment generalises LCS with scores for matches, mismatches and
gaps. It is used to compare DNA sequences and is also solved with a 2D dynamic
programming table.
